"use client";

import {
  CallExplorer,
  isOpsLogLevel,
  LogExplorer,
  type CallExplorerProps,
  type LogExplorerProps,
  type OpsEnvelope,
  type OpsInboundRequestRecord,
  type OpsLogRecord,
  type OpsOutboundCallsData,
} from "@kor-travel/ui/ops";
import { useCallback, useDeferredValue, useState } from "react";

import { getJson, pathWithQuery } from "@/api/client";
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

export function LogsClient({
  initialTab,
  initialLevel,
}: { initialTab?: string; initialLevel?: string } = {}) {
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
      <Tabs value={tab} onValueChange={setTab}>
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
            sources={["system", "request", "audit"]}
            defaultFilters={isOpsLogLevel(normalizedLevel) ? { min_level: normalizedLevel } : undefined}
            fetchPage={fetchLogs}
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
          />
        </TabsContent>
      </Tabs>
    </AdminShell>
  );
}
