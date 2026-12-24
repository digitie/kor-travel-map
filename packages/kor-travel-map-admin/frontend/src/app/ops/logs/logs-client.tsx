"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (list) · design-system: design.md · designed-as-app

import {
  CallExplorer,
  OpsLogWorkspace,
  opsNavLabel,
  createOpsLogTailFeed,
  logTailFilter,
  RequestExplorer,
  isOpsLogLevel,
  LogExplorer,
  OpsLiveRejection,
  logRecordFromLiveEvent,
  type LogExplorerProps,
  type OpsLogRecord,
  type OpsLogSnapshot,
  type OpsLogFilters,
} from "@kor-travel/ui/ops";
import { RefreshCwIcon } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useDeferredValue, useState } from "react";

import { invalidateMapOps, mapCalls, mapOps } from "@/api/map-ops";
import { useMapLogLive } from "@/api/live";
import { useMapAccess } from "@/components/map-ops-controls";
import { AdminShell } from "@/components/admin-shell";
import { FilterBar, FilterField } from "@/components/filter-bar";
import { ShellActionLabel } from "@/components/shell-action-label";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { createLogReader, loadTimeline, publicLog, timelineLinks } from "./console";

function LogConsole() {
  const [loadLogs] = useState(createLogReader);
  return (
    <OpsLogWorkspace
      loadLogs={loadLogs}
      loadTimeline={loadTimeline}
      links={timelineLinks}
      scopeNote="최소 수준을 적용한 뒤 시스템·감사·요청별 최신 100건에서 기간과 검색어를 확인합니다. 실행 탭은 실행 ID가 있는 시스템 로그만 보여줍니다. 감사 기록은 관리자가 모든 계정의 것을, 운영자는 자기 것만 봅니다."
      requestNote="요청 기록은 서버에 저장된 표본입니다. 요청 ID를 입력하고 Enter를 누르면 목록 밖의 요청도 조회합니다."
    />
  );
}

const logSubscriptionName = (filters: OpsLogFilters) =>
  `logs-${filters.source}-${filters.min_level ?? 'all'}`;

const requestHref = (id: string) => `/ops/logs/request/${encodeURIComponent(id)}`;

function selectedTab(requested?: string | null, level?: string) {
  if (requested === "api" || requested === "system") return requested;
  return !requested && isOpsLogLevel(level?.toUpperCase()) ? "system" : "console";
}

function logsHref(value: string) {
  const url = new URL(window.location.href);
  if (value === "console") {
    url.searchParams.delete("level");
    url.searchParams.delete("tab");
  } else {
    url.searchParams.set("tab", value);
  }
  return url.pathname + url.search;
}

// 실시간 탭은 요청 ID 서버 필터와 원천별 커서·검색을 지원한다.
function logPageReader(logRequestId: string): LogExplorerProps["fetchPage"] {
  return async ({ filters, cursor, pageSize }, signal) => {
    const { data, meta } = await mapOps.read<{ items: OpsLogRecord[] }>(signal, "/logs", {
      ...filters, cursor, page_size: pageSize, request_id: logRequestId || undefined,
    });
    if (data.items.length > pageSize || new Set(data.items.map(row => row.log_id)).size !== data.items.length ||
        (meta.page?.next_cursor != null && (!meta.page.next_cursor || meta.page.next_cursor === cursor))) {
      throw new Error("로그 목록을 확인하세요.");
    }
    const items = data.items.map(row => {
      if (row.source !== filters.source || (logRequestId && row.request_id !== logRequestId)) {
        throw new Error("로그 조회 조건이 일치하지 않습니다.");
      }
      return publicLog(row);
    });
    return { items, nextCursor: meta.page?.next_cursor, sources: meta.sources,
      liveCursor: meta.live_cursor, ledgerId: meta.ledger_id };
  };
}

export function LogsClient({
  initialTab,
  initialLevel,
}: { initialTab?: string; initialLevel?: string } = {}) {
  const params = useSearchParams();
  const level = params ? params.get("level") ?? undefined : initialLevel;
  const active = selectedTab(params ? params.get("tab") : initialTab, level);
  const access = useMapAccess();
  if (!access?.capabilities.has(active === "api" ? "calls" : "logs")) {
    return <p role="alert">이 화면의 조회 권한이 없습니다.</p>;
  }
  const logs = access.capabilities.has("logs");
  return (
    <LogsTabs
      key={level} tab={active} initialLevel={level}
      showLogs={logs} showCalls={access.capabilities.has("calls")}
      canTail={logs && access.capabilities.has("live") && access.topics.has("log.tail")}
    />
  );
}

type LogCursor = OpsLogSnapshot & { requestId: string };

function hasPosition(snapshot: OpsLogSnapshot): snapshot is OpsLogSnapshot & { liveCursor: string; ledgerId: string } {
  return !!snapshot.liveCursor && /^\d+$/.test(snapshot.liveCursor) && !!snapshot.ledgerId?.trim();
}

function useLogSubscription({ enabled, feed, logCursor, logRequestId, restart, setLiveError }: {
  enabled: boolean;
  feed: ReturnType<typeof createOpsLogTailFeed>;
  logCursor: LogCursor | null;
  logRequestId: string;
  restart: () => void;
  setLiveError: (reason: string) => void;
}) {
  const ready = enabled && logCursor && hasPosition(logCursor) && logCursor.filters.source === "system"
    && logCursor.requestId === logRequestId;
  return useMapLogLive({
    enabled: Boolean(ready),
    subs: ready
      ? [{
          name: logSubscriptionName(logCursor.filters),
          topic: "log.tail",
          filter: logTailFilter(logCursor.filters),
          since: logCursor.liveCursor,
          ledgerId: logCursor.ledgerId,
        }]
      : [],
    onEvent: (name, event) => {
      if (!ready || event.topic !== "log.tail" ||
          name !== logSubscriptionName(logCursor.filters)) return;
      const row = logRecordFromLiveEvent(event);
      if (!row || row.source !== "system" || (logRequestId && row.request_id !== logRequestId)) return;
      try {
        feed.push({ ...event, data: publicLog(row) });
      } catch {
        setLiveError("error:INVALID_EVENT");
      }
    },
    onReset: (name, reason) => {
      if (!ready || name !== logSubscriptionName(logCursor.filters)) return;
      if (reason.startsWith("error:")) {
        if (/^error:(?:SCOPE_DENIED|FORBIDDEN|UNAUTHORIZED)$/.test(reason)) invalidateMapOps();
        setLiveError(reason);
        return;
      }
      // 원장 교체 시 기존 대기열과 구독을 버리고 새 첫 쪽의 위치로 연결한다.
      restart();
    },
  });
}

// 탭 이동 시 구독 위치는 초기화하되 요청 ID와 조회 조건은 유지한다.
function useSystemLogs(tab: string, canTail: boolean, initialLevel?: string) {
  const [feed] = useState(createOpsLogTailFeed);
  const [logCursor, setLogCursor] = useState<LogCursor | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [liveError, setLiveError] = useState<string | null>(null);
  function restart() {
    setLiveError(null);
    setLogCursor(null);
    setRefreshKey((key) => key + 1);
  }
  const [requestId, setRequestId] = useState("");
  function changeRequestId(value: string) {
    restart();
    setRequestId(value);
  }
  const logRequestId = requestId.trim();
  const normalizedLevel = initialLevel?.toUpperCase();
  const [filters, setFilters] = useState<OpsLogFilters>(() => ({
    source: "system",
    min_level: isOpsLogLevel(normalizedLevel) ? normalizedLevel : undefined,
  }));
  const live = useLogSubscription({
    enabled: canTail && tab === "system" && !liveError,
    feed, logCursor, logRequestId, restart, setLiveError,
  });

  const handleSnapshot = useCallback((snapshot: OpsLogSnapshot) => {
    setLogCursor({ ...snapshot, requestId: logRequestId });
    if (snapshot.filters.source === "system" && !hasPosition(snapshot)) {
      setLiveError("error:SNAPSHOT_INVALID");
    }
  }, [logRequestId]);

  const showTail = canTail && filters.source === "system";

  const explorerProps: LogExplorerProps = {
    sources: ["system", "request", "audit"],
    filters,
    onFiltersChange(next) {
      if (next.source !== filters.source || next.min_level !== filters.min_level) {
        setLogCursor(null);
        setLiveError(null);
      }
      setFilters(next);
    },
    fetchPage: logPageReader(logRequestId),
    live: showTail ? feed : undefined,
    liveState: showTail ? (liveError ? "offline" : live.state) : undefined,
    lastEventAt: live.lastEventAt,
    requestHref,
    onSnapshot: canTail ? handleSnapshot : undefined,
  };
  return {
    requestId, changeRequestId, liveError, restart, explorerProps,
    explorerKey: `${logRequestId}:${refreshKey}`,
  };
}

function LogsTabs({ tab, initialLevel, showLogs, showCalls, canTail }: {
  tab: string;
  initialLevel?: string;
  showLogs: boolean;
  showCalls: boolean;
  canTail: boolean;
}) {
  const router = useRouter();
  const [listRefresh, setListRefresh] = useState(0);
  const logs = useSystemLogs(tab, canTail, initialLevel);

  return (
    <AdminShell
      title={opsNavLabel(tab === "api" ? "calls" : "logs")}
      description="시스템 로그와 API 호출 로그를 조회합니다."
      actions={tab !== "console" && (
        <Button type="button" variant="outline" onClick={() => setListRefresh((key) => key + 1)}>
          <RefreshCwIcon data-icon="inline-start" />
          <ShellActionLabel>새로고침</ShellActionLabel>
        </Button>
      )}
    >
      {showLogs && tab !== "console" && (
        <RequestExplorer className="mb-4" onOpen={(id) => router.push(requestHref(id))} />
      )}
      <Tabs value={tab} onValueChange={(value) => {
        router.push(logsHref(value), { scroll: false });
        logs.restart();
      }}>
        <TabsList variant="line">
          {showLogs && <TabsTrigger value="console">로그</TabsTrigger>}
          {showLogs && <TabsTrigger value="system">실시간 로그</TabsTrigger>}
          {showCalls && <TabsTrigger value="api">API 호출</TabsTrigger>}
        </TabsList>
        {showLogs && <TabsContent className="mt-4 space-y-4" value="console">
          <LogConsole />
        </TabsContent>}
        {showLogs && <TabsContent className="mt-4 space-y-4" value="system">
          <FilterBar>
            <FilterField label="요청 ID">
              <Input
                aria-label="system log request ID"
                value={logs.requestId}
                onChange={(event) => logs.changeRequestId(event.target.value)}
              />
            </FilterField>
          </FilterBar>
          {logs.liveError && (
            <div>
              <OpsLiveRejection reason={logs.liveError} />
              <Button type="button" onClick={logs.restart}>다시 연결</Button>
            </div>
          )}
          <LogExplorer key={logs.explorerKey} {...logs.explorerProps} refreshKey={listRefresh} />
        </TabsContent>}
        {showCalls && <CallsTab refreshKey={listRefresh} showLogs={showLogs} />}
      </Tabs>
    </AdminShell>
  );
}

// 탭 본문이 닫혀도 입력값은 유지하고, 호출 권한을 잃으면 함께 폐기한다.
function CallsTab({ refreshKey, showLogs }: { refreshKey: number; showLogs: boolean }) {
  const [method, setMethod] = useState("");
  const [route, setRoute] = useState("");
  const [status, setStatus] = useState("");
  const inboundMethod = useDeferredValue(method.trim().toUpperCase());
  const inboundRoute = useDeferredValue(route.trim());
  const inboundStatus = status.trim();
  const calls = mapCalls(inboundMethod, inboundRoute, inboundStatus);

  return (
    <TabsContent className="mt-4 space-y-4" value="api">
      <FilterBar>
        <FilterField label="방식">
          <Input aria-label="api log method" value={method} onChange={(event) => setMethod(event.target.value)} />
        </FilterField>
        <FilterField label="경로">
          <Input aria-label="api log path" value={route} onChange={(event) => setRoute(event.target.value)} />
        </FilterField>
        <FilterField label="최소 상태 코드">
          <Input aria-label="api log min status" aria-invalid={!calls} inputMode="numeric" value={status} onChange={(event) => setStatus(event.target.value)} />
        </FilterField>
      </FilterBar>
      {!calls ? (
        <p role="alert">최소 상태 코드는 100부터 599까지 입력하세요.</p>
      ) : (
        <CallExplorer
          key={JSON.stringify([inboundMethod, inboundRoute, inboundStatus])}
          defaultTab="inbound"
          refreshKey={refreshKey}
          {...calls}
          requestHref={showLogs ? requestHref : undefined}
        />
      )}
    </TabsContent>
  );
}
