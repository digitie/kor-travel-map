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
      scopeNote="최소 수준을 적용한 뒤 시스템·감사·요청별 최신 100건에서 기간과 검색어를 확인합니다. 실행 탭은 실행 ID가 있는 시스템 로그만 보여줍니다."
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
  return <LogsTabs key={level} tab={active} initialLevel={level} />;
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

function LogsTabs({ tab, initialLevel }: { tab: string; initialLevel?: string }) {
  const router = useRouter();
  const [feed] = useState(createOpsLogTailFeed);
  const [logCursor, setLogCursor] = useState<LogCursor | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [listRefresh, setListRefresh] = useState(0);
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
  const [method, setMethod] = useState("");
  const [route, setRoute] = useState("");
  const [status, setStatus] = useState("");
  const logRequestId = requestId.trim();
  const inboundMethod = useDeferredValue(method.trim().toUpperCase());
  const inboundRoute = useDeferredValue(route.trim());
  const inboundStatus = status.trim();
  const normalizedLevel = initialLevel?.toUpperCase();
  const [filters, setFilters] = useState<OpsLogFilters>(() => ({
    source: "system",
    min_level: isOpsLogLevel(normalizedLevel) ? normalizedLevel : undefined,
  }));
  const live = useLogSubscription({
    enabled: tab === "system" && !liveError,
    feed, logCursor, logRequestId, restart, setLiveError,
  });

  const handleSnapshot = useCallback((snapshot: OpsLogSnapshot) => {
    setLogCursor({ ...snapshot, requestId: logRequestId });
    if (snapshot.filters.source === "system" && !hasPosition(snapshot)) {
      setLiveError("error:SNAPSHOT_INVALID");
    }
  }, [logRequestId]);

  const calls = mapCalls(inboundMethod, inboundRoute, inboundStatus);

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
      {tab !== "console" && (
        <RequestExplorer className="mb-4" onOpen={(id) => router.push(requestHref(id))} />
      )}
      <Tabs value={tab} onValueChange={(value) => {
        router.push(logsHref(value), { scroll: false });
        restart();
      }}>
        <TabsList variant="line">
          <TabsTrigger value="console">로그</TabsTrigger>
          <TabsTrigger value="system">실시간 로그</TabsTrigger>
          <TabsTrigger value="api">API 호출</TabsTrigger>
        </TabsList>
        <TabsContent className="mt-4 space-y-4" value="console">
          <LogConsole />
        </TabsContent>
        <TabsContent className="mt-4 space-y-4" value="system">
          <FilterBar>
            <FilterField label="요청 ID">
              <Input aria-label="system log request ID" value={requestId} onChange={(event) => changeRequestId(event.target.value)} />
            </FilterField>
          </FilterBar>
          {liveError && (
            <div>
              <OpsLiveRejection reason={liveError} />
              <Button type="button" onClick={restart}>다시 연결</Button>
            </div>
          )}
          <LogExplorer
            key={`${logRequestId}:${refreshKey}`}
            sources={["system", "request", "audit"]}
            filters={filters}
            onFiltersChange={next => {
              if (next.source !== filters.source || next.min_level !== filters.min_level) {
                setLogCursor(null);
                setLiveError(null);
              }
              setFilters(next);
            }}
            fetchPage={logPageReader(logRequestId)}
            live={filters.source === "system" ? feed : undefined}
            liveState={filters.source === "system" ? (liveError ? "offline" : live.state) : undefined}
            refreshKey={listRefresh}
            lastEventAt={live.lastEventAt}
            requestHref={requestHref}
            onSnapshot={handleSnapshot}
          />
        </TabsContent>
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
              refreshKey={listRefresh}
              {...calls}
              requestHref={requestHref}
            />
          )}
        </TabsContent>
      </Tabs>
    </AdminShell>
  );
}
