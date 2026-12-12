"use client";

// 운영 화면 실시간 무효화 — common `useOpsLive`(kor-travel-common ops console 설계 §5, ADR-022) 위의 얇은 TanStack 어댑터.
//
// 흐름
// 1. `GET {ops}/capabilities`(BFF 프록시)의 `meta.live_cursor`·`ledger_id`를 읽는다.
// 2. 그 cursor를 `since`로 Map 원장 topic(`x.map.*`)을 구독하고, **그 뒤** 화면 query를 한 번 무효화한다 —
//    cursor가 스냅샷보다 앞서므로 그 사이 변화는 이벤트로 온다(설계 §5.6 "cursor를 먼저 읽는다").
// 3. 이벤트마다 해당 query를 무효화(refetch)한다. 이벤트 data를 화면에 직접 반영하지 않는다.
// 4. `reset`(재전송 창 초과·backpressure)을 받으면 cursor를 다시 읽어 `resume`하고 다시 무효화한다.
// 연결·재연결·lease(15분)·polling 대체·close code 처리는 common 클라이언트가 맡는다.

import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useOpsLive, type LivePollData, type OpsLiveResume, type OpsLiveState, type OpsLiveSubscription } from "@kor-travel/ui/ops";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { subscribeAdminLogout } from "@/lib/admin-auth-events";

import { invalidateOpsDatasetQueries } from "./datasets";
import { publicUrlEnv } from "./env";

export type OpsLiveConnectionState =
  | "disabled"
  | "connecting"
  | "live"
  | "reconnecting"
  | "polling"
  | "unauthorized"
  | "unavailable";

export type OpsLiveMode = "disabled" | "standby" | "live" | "polling";

const OPS_LIVE_STATE_LABELS: Record<OpsLiveConnectionState, string> = {
  disabled: "자동 갱신 꺼짐",
  connecting: "연결 중",
  live: "실시간",
  reconnecting: "재연결 중",
  polling: "REST 폴링",
  unauthorized: "로그인 필요",
  unavailable: "WebSocket 미지원",
};

export function opsLiveConnectionLabel(state: OpsLiveConnectionState): string {
  return OPS_LIVE_STATE_LABELS[state];
}

/**
 * 화면이 구독하는 논리 topic. 각 논리 topic은 Map 원장 topic 구독 하나 이상으로 바뀐다
 * (`ledgerSubscriptionsFor`). 이름은 종전 `/v1/ops/live` topic을 그대로 둔다 — 화면 코드가 바뀌지 않게.
 */
export type OpsLiveTopic =
  | "import_jobs"
  | "feature_update_requests"
  | "offline_uploads"
  | "dagster_runs"
  | "provider_sync"
  | "dataset_projection"
  | "dagster_schedules"
  | `import_job:${string}`
  | `import_job_events:${string}`
  | `feature_update_request:${string}`
  | `offline_upload:${string}`
  | `dagster_run:${string}`;

export type OpsLiveDomainEventKind =
  | "operation"
  | "provider_dataset"
  | "dagster_run"
  | "schedule";

export type OpsLiveDomainEvent = {
  kind: OpsLiveDomainEventKind;
  topic: string;
};

export type OpsLiveInvalidationAdapter = {
  invalidateDagsterRun?: (queryClient: QueryClient, event: OpsLiveDomainEvent) => void;
  invalidateOperation?: (queryClient: QueryClient, event: OpsLiveDomainEvent) => void;
  invalidateProviderDataset?: (queryClient: QueryClient, event: OpsLiveDomainEvent) => void;
  invalidateSchedule?: (queryClient: QueryClient, event: OpsLiveDomainEvent) => void;
};

type LedgerSubscription = {
  topic: string;
  filter?: Record<string, string>;
};

const LIVE_BASE_URL = publicUrlEnv(
  process.env.NEXT_PUBLIC_KOR_TRAVEL_MAP_API,
  "NEXT_PUBLIC_KOR_TRAVEL_MAP_API",
  "http://127.0.0.1:12701",
);

/**
 * ops-live WebSocket 전역 kill-switch (#503). mocked e2e는 `e2e/ws-isolation.ts`가 1차 방어선이고
 * 이 값은 빌드 타임 보조 수단이다. production 기본은 enabled다.
 */
const OPS_LIVE_DISABLED = process.env.NEXT_PUBLIC_DISABLE_OPS_LIVE === "1";

const CAPABILITIES_PATH = "/api/proxy/v1/ops/capabilities";
const POLL_PATH = "/api/proxy/v1/ops/live/events";
const TICKET_PATH = "/api/ops/live-ticket";

class OpsLiveAuthError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OpsLiveAuthError";
  }
}

function buildOpsLiveUrl(): string {
  const url = new URL(LIVE_BASE_URL);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = `${url.pathname.replace(/\/+$/, "")}/v1/ops/live`;
  url.search = "";
  url.hash = "";
  return url.toString();
}

/** 논리 topic → Map 원장 topic 구독(필터는 이벤트 `data` 키, API `MAP_LIVE_TOPICS`와 같다). */
function ledgerSubscriptionsFor(topic: OpsLiveTopic): LedgerSubscription[] {
  const id = (prefix: string) => topic.slice(prefix.length);
  if (topic === "import_jobs" || topic === "dagster_runs") {
    // 종전 `dagster_runs`도 import job의 Dagster run 연결에서만 파생됐다(Dagster 자체는 PR2 브리지).
    return [{ topic: "x.map.import_job" }];
  }
  if (topic === "feature_update_requests") {
    return [
      { topic: "x.map.feature_update_request" },
      { topic: "x.map.import_job", filter: { job_kind: "feature_update_request" } },
    ];
  }
  if (topic === "offline_uploads") return [{ topic: "x.map.offline_upload" }];
  if (topic === "provider_sync") return [{ topic: "x.map.provider_sync" }];
  if (topic === "dataset_projection") return [{ topic: "x.map.dataset_projection" }];
  if (topic === "dagster_schedules") return [{ topic: "x.map.dagster_schedules" }];
  if (topic.startsWith("import_job_events:")) {
    return [{ topic: "x.map.import_job_event", filter: { job_id: id("import_job_events:") } }];
  }
  if (topic.startsWith("import_job:")) {
    return [{ topic: "x.map.import_job", filter: { job_id: id("import_job:") } }];
  }
  if (topic.startsWith("feature_update_request:")) {
    const requestId = id("feature_update_request:");
    return [
      { topic: "x.map.feature_update_request", filter: { request_id: requestId } },
      { topic: "x.map.import_job", filter: { request_id: requestId } },
    ];
  }
  if (topic.startsWith("offline_upload:")) {
    return [{ topic: "x.map.offline_upload", filter: { upload_id: id("offline_upload:") } }];
  }
  if (topic.startsWith("dagster_run:")) {
    return [{ topic: "x.map.import_job", filter: { dagster_run_id: id("dagster_run:") } }];
  }
  return [];
}

function canonicalTopicDependency(topics: readonly OpsLiveTopic[]): string {
  return JSON.stringify(Array.from(new Set(topics)).sort());
}

function topicsFromDependency(dependency: string): OpsLiveTopic[] {
  return JSON.parse(dependency) as OpsLiveTopic[];
}

type PlannedSubscription = LedgerSubscription & { name: string; logical: OpsLiveTopic };

/** 구독 이름은 `t<논리 topic 순번>.<원장 구독 순번>` — 연결 사이에서 안정적이고 48자 이하다. */
function planSubscriptions(topics: readonly OpsLiveTopic[]): PlannedSubscription[] {
  return topics.flatMap((logical, i) =>
    ledgerSubscriptionsFor(logical).map((sub, j) => ({ ...sub, name: `t${i}.${j}`, logical })),
  );
}

async function fetchOpsLiveTicket(): Promise<string> {
  const response = await fetch(TICKET_PATH, {
    method: "POST",
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (response.status === 401) throw new OpsLiveAuthError("ops live 로그인이 필요합니다.");
  if (!response.ok) throw new Error(`ops live ticket 발급 실패 (${response.status})`);
  const body = (await response.json()) as { data?: { ticket?: unknown } };
  if (typeof body.data?.ticket !== "string" || !body.data.ticket.startsWith("kt1.")) {
    throw new Error("ops live ticket 응답 형식이 올바르지 않습니다.");
  }
  return body.data.ticket;
}

type LiveCursor = { since: string; ledgerId: string | null };

async function fetchLiveCursor(): Promise<LiveCursor> {
  const response = await fetch(CAPABILITIES_PATH, {
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (response.status === 401) throw new OpsLiveAuthError("ops live 로그인이 필요합니다.");
  if (!response.ok) throw new Error(`ops live cursor 조회 실패 (${response.status})`);
  const body = (await response.json()) as { meta?: { live_cursor?: unknown; ledger_id?: unknown } };
  const since = body.meta?.live_cursor;
  if (typeof since !== "string" || !/^[0-9]+$/.test(since)) {
    throw new Error("ops live cursor 응답 형식이 올바르지 않습니다.");
  }
  return { since, ledgerId: typeof body.meta?.ledger_id === "string" ? body.meta.ledger_id : null };
}

async function pollOpsLive(subsParam: string): Promise<LivePollData> {
  const url = `${POLL_PATH}?subs=${encodeURIComponent(subsParam)}&max_events=500`;
  const response = await fetch(url, {
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (!response.ok) throw new Error(`ops live polling 실패 (${response.status})`);
  const body = (await response.json()) as { data: LivePollData };
  return body.data;
}

function invalidateFeatureSurfaces(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ["features"] });
  void queryClient.invalidateQueries({ queryKey: ["feature"] });
  void queryClient.invalidateQueries({ queryKey: ["admin-features"] });
}

function invalidatePipelineLivePage(queryClient: QueryClient, surface: "executions" | "events") {
  void queryClient.invalidateQueries({
    predicate: (query) => {
      const key = query.queryKey;
      return key[0] === "pipeline" && key[1] === surface && key[2] === "live";
    },
  });
}

function invalidatePipelineExecutionDetails(queryClient: QueryClient) {
  void queryClient.invalidateQueries({ queryKey: ["pipeline", "execution"] });
}

function invalidatePipelineSurfaces(queryClient: QueryClient) {
  invalidatePipelineLivePage(queryClient, "executions");
  void queryClient.invalidateQueries({ queryKey: ["pipeline", "overview"] });
  invalidatePipelineLivePage(queryClient, "events");
}

function domainEventsForTopic(topic: string): OpsLiveDomainEvent[] {
  const events: OpsLiveDomainEvent[] = [];
  if (
    topic === "import_jobs" ||
    topic.startsWith("import_job:") ||
    topic.startsWith("import_job_events:") ||
    topic === "feature_update_requests" ||
    topic.startsWith("feature_update_request:") ||
    topic === "offline_uploads" ||
    topic.startsWith("offline_upload:")
  ) {
    events.push({ kind: "operation", topic });
  }
  if (
    topic === "provider_sync" ||
    topic === "dataset_projection" ||
    topic === "feature_update_requests" ||
    topic.startsWith("feature_update_request:")
  ) {
    events.push({ kind: "provider_dataset", topic });
  }
  if (topic === "dagster_runs" || topic.startsWith("dagster_run:")) {
    events.push({ kind: "dagster_run", topic });
    events.push({ kind: "operation", topic });
  }
  if (topic === "dagster_schedules") {
    events.push({ kind: "schedule", topic });
  }
  return events;
}

function routeDomainInvalidation(
  queryClient: QueryClient,
  topic: string,
  adapter: OpsLiveInvalidationAdapter | undefined,
) {
  if (!adapter) return;
  for (const event of domainEventsForTopic(topic)) {
    if (event.kind === "operation") adapter.invalidateOperation?.(queryClient, event);
    else if (event.kind === "provider_dataset") adapter.invalidateProviderDataset?.(queryClient, event);
    else if (event.kind === "dagster_run") adapter.invalidateDagsterRun?.(queryClient, event);
    else adapter.invalidateSchedule?.(queryClient, event);
  }
}

function topicId(topic: string, prefix: string) {
  return topic.slice(prefix.length);
}

/** 논리 topic의 화면 query를 무효화한다(종전 `/v1/ops/live` 무효화 규칙 그대로). */
function invalidateLiveTopic(
  queryClient: QueryClient,
  topic: string,
  adapter?: OpsLiveInvalidationAdapter,
) {
  routeDomainInvalidation(queryClient, topic, adapter);
  if (topic === "import_jobs") {
    invalidatePipelineExecutionDetails(queryClient);
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic.startsWith("import_job_events:")) {
    const jobId = topicId(topic, "import_job_events:");
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "execution", "import_job", jobId] });
    invalidatePipelineLivePage(queryClient, "events");
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic.startsWith("import_job:")) {
    const jobId = topicId(topic, "import_job:");
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "execution", "import_job", jobId] });
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic === "feature_update_requests") {
    invalidateFeatureSurfaces(queryClient);
    invalidatePipelineExecutionDetails(queryClient);
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic.startsWith("feature_update_request:")) {
    const requestId = topicId(topic, "feature_update_request:");
    void queryClient.invalidateQueries({
      queryKey: ["pipeline", "execution", "update_request", requestId],
    });
    invalidateFeatureSurfaces(queryClient);
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic === "offline_uploads") {
    void queryClient.invalidateQueries({ queryKey: ["offline-uploads"] });
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic.startsWith("offline_upload:")) {
    void queryClient.invalidateQueries({ queryKey: ["offline-upload", topicId(topic, "offline_upload:")] });
    void queryClient.invalidateQueries({ queryKey: ["offline-uploads"] });
    invalidatePipelineSurfaces(queryClient);
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic === "provider_sync" || topic === "dataset_projection") {
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic === "dagster_runs") {
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "dagster-runs"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "dagster-run"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "overview"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "schedules"] });
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic.startsWith("dagster_run:")) {
    const runId = topicId(topic, "dagster_run:");
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "dagster-run", runId] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "dagster-runs"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "overview"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "schedules"] });
    invalidateOpsDatasetQueries(queryClient);
    return;
  }
  if (topic === "dagster_schedules") {
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "schedules"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "overview"] });
    invalidateOpsDatasetQueries(queryClient);
  }
}

function connectionState(state: OpsLiveState): OpsLiveConnectionState {
  if (state === "idle") return "connecting";
  if (state === "offline") return "reconnecting";
  return state;
}

export const __testing = {
  buildOpsLiveUrl,
  canonicalTopicDependency,
  connectionState,
  domainEventsForTopic,
  fetchLiveCursor,
  fetchOpsLiveTicket,
  invalidateLiveTopic,
  ledgerSubscriptionsFor,
  planSubscriptions,
  pollOpsLive,
  topicsFromDependency,
};

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function liveStatus(input: {
  browserSupportsWebSocket: boolean;
  loggedOut: boolean;
  disabled: boolean;
  state: OpsLiveState;
}): { state: OpsLiveConnectionState; mode: OpsLiveMode } {
  let state: OpsLiveConnectionState;
  if (!input.browserSupportsWebSocket) state = "unavailable";
  else if (input.loggedOut) state = "unauthorized";
  else if (input.disabled) state = "disabled";
  else state = connectionState(input.state);
  const mode: OpsLiveMode = MODE_BY_STATE[state];
  return { state, mode };
}

const MODE_BY_STATE: Record<OpsLiveConnectionState, OpsLiveMode> = {
  disabled: "disabled",
  unauthorized: "disabled",
  live: "live",
  polling: "polling",
  unavailable: "polling",
  connecting: "standby",
  reconnecting: "standby",
};

type LiveErrorSink = {
  setLastError: (message: string | null) => void;
  setLoggedOut: (value: boolean) => void;
};

/** 1·2: cursor를 읽고(구독 since) 그 **뒤** 화면 query를 다시 읽는다. */
function useLiveCursor(
  enabled: boolean,
  invalidateAll: () => void,
  sink: LiveErrorSink,
): LiveCursor | null {
  const [cursor, setCursor] = useState<LiveCursor | null>(null);
  const { setLastError, setLoggedOut } = sink;
  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    const load = async () => {
      try {
        const next = await fetchLiveCursor();
        if (cancelled) return;
        setCursor(next);
        setLastError(null);
        invalidateAll();
      } catch (error) {
        if (cancelled) return;
        if (error instanceof OpsLiveAuthError) setLoggedOut(true);
        setLastError(errorText(error));
      }
    };
    void load();
    return () => {
      cancelled = true;
    };
  }, [enabled, invalidateAll, setLastError, setLoggedOut]);
  // 꺼진 동안의 옛 cursor는 쓰지 않는다 — 다시 켜지면 위 effect가 새 cursor를 읽는다.
  return enabled ? cursor : null;
}

function useLiveHandlers(
  planned: readonly PlannedSubscription[],
  queryClient: QueryClient,
  adapterRef: { current: OpsLiveInvalidationAdapter | undefined },
  sink: LiveErrorSink,
) {
  const { setLastError, setLoggedOut } = sink;
  const logicalByName = useMemo(
    () => new Map(planned.map((sub) => [sub.name, sub.logical] as const)),
    [planned],
  );
  const invalidateByName = useCallback(
    (name: string) => {
      const logical = logicalByName.get(name);
      if (logical) invalidateLiveTopic(queryClient, logical, adapterRef.current);
    },
    [logicalByName, queryClient, adapterRef],
  );
  const onReset = useCallback(
    (name: string, reason: string, resume: OpsLiveResume) => {
      if (reason.startsWith("error:")) {
        // 서버가 구독을 거절했다(권한·필터) — 그대로 다시 부르면 같은 거절이 반복된다.
        setLastError(`ops live 구독 거절: ${reason.slice("error:".length)}`);
        return;
      }
      // 4: 새 cursor로 잇고 그 뒤 스냅샷을 다시 읽는다.
      const resumeFromCursor = async () => {
        try {
          const next = await fetchLiveCursor();
          resume(next.since, next.ledgerId);
          invalidateByName(name);
        } catch (error) {
          setLastError(errorText(error));
        }
      };
      void resumeFromCursor();
    },
    [invalidateByName, setLastError],
  );
  const getTicket = useCallback(async () => {
    try {
      return await fetchOpsLiveTicket();
    } catch (error) {
      if (error instanceof OpsLiveAuthError) setLoggedOut(true);
      setLastError(errorText(error));
      throw error;
    }
  }, [setLastError, setLoggedOut]);
  return { onEvent: invalidateByName, onReset, getTicket };
}

export function useOpsLiveInvalidation({
  topics,
  enabled = true,
  invalidationAdapter,
}: {
  topics: readonly OpsLiveTopic[];
  enabled?: boolean;
  invalidationAdapter?: OpsLiveInvalidationAdapter;
}) {
  const queryClient = useQueryClient();
  const browserSupportsWebSocket = typeof window === "undefined" || "WebSocket" in window;
  const topicDependency = canonicalTopicDependency(topics);
  const stableTopics = useMemo(() => topicsFromDependency(topicDependency), [topicDependency]);
  const planned = useMemo(() => planSubscriptions(stableTopics), [stableTopics]);
  const adapterRef = useRef(invalidationAdapter);
  const [lastError, setLastError] = useState<string | null>(null);
  const [loggedOut, setLoggedOut] = useState(false);
  const sink = useMemo(() => ({ setLastError, setLoggedOut }), []);
  const disabled = !enabled || OPS_LIVE_DISABLED || planned.length === 0;
  const effectiveEnabled = !disabled && !loggedOut && browserSupportsWebSocket;

  useEffect(() => {
    adapterRef.current = invalidationAdapter;
  }, [invalidationAdapter]);

  useEffect(
    () =>
      subscribeAdminLogout(() => {
        setLoggedOut(true);
        setLastError("로그아웃되어 ops live 연결을 종료했습니다.");
      }),
    [],
  );

  const invalidateAll = useCallback(() => {
    for (const topic of stableTopics) invalidateLiveTopic(queryClient, topic, adapterRef.current);
  }, [queryClient, stableTopics]);
  const cursor = useLiveCursor(effectiveEnabled, invalidateAll, sink);
  const subs = useMemo<OpsLiveSubscription[]>(
    () =>
      planned.map((sub) => ({
        name: sub.name,
        topic: sub.topic,
        filter: sub.filter ?? null,
        since: cursor?.since ?? null,
        ledgerId: cursor?.ledgerId ?? null,
        durable: true,
      })),
    [planned, cursor],
  );
  const handlers = useLiveHandlers(planned, queryClient, adapterRef, sink);
  const live = useOpsLive({
    url: useMemo(() => buildOpsLiveUrl(), []),
    ...handlers,
    subs,
    poll: pollOpsLive,
    enabled: effectiveEnabled,
  });
  const status = liveStatus({ browserSupportsWebSocket, loggedOut, disabled, state: live.state });
  return { ...status, lastError, topics: stableTopics, lastEventAt: live.lastEventAt };
}
