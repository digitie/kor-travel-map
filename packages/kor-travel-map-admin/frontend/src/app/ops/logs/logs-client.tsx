"use client";

import {
  CallExplorer,
  createOpsLogTailFeed,
  logTailFilter,
  RequestExplorer,
  isOpsLogLevel,
  LogExplorer,
  type CallExplorerProps,
  type LogExplorerProps,
  type OpsEnvelope,
  type OpsInboundRequestRecord,
  type OpsLogRecord,
  type OpsLogSnapshot,
  type OpsLogFilters,
  type OpsLiveResume,
  type OpsOutboundCallsData,
} from "@kor-travel/ui/ops";
import { useRouter } from "next/navigation";
import { useCallback, useDeferredValue, useRef, useState } from "react";

import { getJson, pathWithQuery } from "@/api/client";
import { useMapLogLive } from "@/api/live";
import { AdminShell } from "@/components/admin-shell";
import { FilterBar, FilterField } from "@/components/filter-bar";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

function page<T>({ data, meta }: OpsEnvelope<{ items: T[] }>) {
  return {
    items: data.items,
    nextCursor: meta.page?.next_cursor,
    sources: meta.sources,
    liveCursor: meta.live_cursor,
    ledgerId: meta.ledger_id,
  };
}

const fetchOutbound: CallExplorerProps["fetchOutbound"] = async (signal) => {
  const response = await getJson<OpsEnvelope<OpsOutboundCallsData>>(
    "/v1/ops/calls/outbound", { signal },
  );
  return { data: response.data, sources: response.meta.sources };
};

const logSubscriptionName = (filters: OpsLogFilters) =>
  `logs-${filters.source}-${filters.min_level ?? 'all'}`;

const requestHref = (id: string) => `/ops/logs/request/${encodeURIComponent(id)}`;

export function LogsClient({
  initialTab,
  initialLevel,
}: { initialTab?: string; initialLevel?: string } = {}) {
  const router = useRouter();
  const [feed] = useState(createOpsLogTailFeed);
  const [logCursor, setLogCursor] = useState<OpsLogSnapshot & { requestId: string } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const resumeLog = useRef<{ name: string; resume: OpsLiveResume } | null>(null);
  const [tab, setTab] = useState(initialTab === "api" ? "api" : "system");
  const [requestId, setRequestId] = useState("");
  const [method, setMethod] = useState("");
  const [route, setRoute] = useState("");
  const [status, setStatus] = useState("");
  const logRequestId = useDeferredValue(requestId.trim());
  const inboundMethod = useDeferredValue(method.trim().toUpperCase());
  const inboundRoute = useDeferredValue(route.trim());
  const inboundStatus = useDeferredValue(status.trim());
  const normalizedLevel = initialLevel?.toUpperCase();
  const live = useMapLogLive({
    enabled: tab === "system" && Boolean(logCursor?.liveCursor && logCursor.requestId === logRequestId),
    subs: logCursor?.liveCursor && logCursor.requestId === logRequestId
      ? [{
          name: logSubscriptionName(logCursor.filters),
          topic: "log.tail",
          filter: logTailFilter(logCursor.filters),
          since: logCursor.liveCursor,
          ledgerId: logCursor.ledgerId,
        }]
      : [],
    onEvent: (_name, event) => {
      if (!logRequestId || event.data.request_id === logRequestId) feed.push(event);
    },
    onReset: (name, reason, resume) => {
      if (reason.startsWith("error:")) return;
      resumeLog.current = { name, resume };
      setRefreshKey((current) => current + 1);
    },
  });

  const fetchLogs: LogExplorerProps["fetchPage"] = useCallback(
    async ({ filters, cursor, pageSize }, signal) => page(
      await getJson<OpsEnvelope<{ items: OpsLogRecord[] }>>(
        pathWithQuery("/v1/ops/logs", {
          ...filters,
          cursor,
          page_size: pageSize,
          request_id: logRequestId || undefined,
        }),
        { signal },
      ),
    ),
    [logRequestId],
  );

  const fetchInbound: NonNullable<CallExplorerProps["fetchInbound"]> = useCallback(
    async ({ cursor, pageSize }, signal) => page(
      await getJson<OpsEnvelope<{ items: OpsInboundRequestRecord[] }>>(
        pathWithQuery("/v1/ops/calls/inbound", {
          cursor,
          page_size: pageSize,
          method: inboundMethod || undefined,
          route: inboundRoute || undefined,
          min_status: /^[1-5][0-9]{2}$/.test(inboundStatus) ? Number(inboundStatus) : undefined,
        }),
        { signal },
      ),
    ),
    [inboundMethod, inboundRoute, inboundStatus],
  );

  return (
    <AdminShell title="운영 로그">
      <RequestExplorer className="mb-4" onOpen={(id) => router.push(requestHref(id))} />
      <Tabs value={tab} onValueChange={(value) => {
        setTab(value);
        setLogCursor(null);
        resumeLog.current = null;
      }}>
        <TabsList variant="line">
          <TabsTrigger value="system">로그</TabsTrigger>
          <TabsTrigger value="api">API 호출</TabsTrigger>
        </TabsList>
        <TabsContent className="mt-4 space-y-4" value="system">
          <FilterBar>
            <FilterField label="요청 ID">
              <Input aria-label="system log request ID" value={requestId} onChange={(event) => setRequestId(event.target.value)} />
            </FilterField>
          </FilterBar>
          <LogExplorer
            key={logRequestId}
            sources={["system", "request", "audit", "run"]}
            defaultFilters={isOpsLogLevel(normalizedLevel) ? { min_level: normalizedLevel } : undefined}
            fetchPage={fetchLogs}
            live={feed}
            liveState={live.state}
            lastEventAt={live.lastEventAt}
            refreshKey={refreshKey}
            requestHref={requestHref}
            onSnapshot={(snapshot) => {
              setLogCursor({ ...snapshot, requestId: logRequestId });
              const pending = resumeLog.current;
              if (snapshot.liveCursor && pending?.name === logSubscriptionName(snapshot.filters)) {
                pending.resume(snapshot.liveCursor, snapshot.ledgerId);
              }
              resumeLog.current = null;
            }}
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
              <Input aria-label="api log min status" inputMode="numeric" value={status} onChange={(event) => setStatus(event.target.value)} />
            </FilterField>
          </FilterBar>
          <CallExplorer
            key={JSON.stringify([inboundMethod, inboundRoute, inboundStatus])}
            defaultTab="inbound"
            fetchInbound={fetchInbound}
            fetchOutbound={fetchOutbound}
            requestHref={requestHref}
          />
        </TabsContent>
      </Tabs>
    </AdminShell>
  );
}
