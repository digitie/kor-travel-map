"use client";

// 운영 화면 실시간 무효화 — common `useOpsLive`(kor-travel-common ops console 설계 §5, ADR-022) 위의 얇은 TanStack 어댑터.
//
// 흐름
// 1. `GET {ops}/capabilities`(BFF 프록시)의 `meta.live_cursor`·`ledger_id`를 읽는다.
// 2. 그 cursor를 `since`로 Map 원장 topic(`x.map.*`)을 구독하고, **그 뒤** 화면 query를 한 번 무효화한다 —
//    cursor가 스냅샷보다 앞서므로 그 사이 변화는 이벤트로 온다(설계 §5.6 "cursor를 먼저 읽는다").
// 3. 이벤트마다 해당 query를 무효화(refetch)한다. 이벤트 data를 화면에 직접 반영하지 않는다.
// 4. `reset`(재전송 창 초과·backpressure)을 받으면 cursor를 다시 읽고 스냅샷과 구독을 새로 시작한다.
// 연결·재연결·lease(15분)·polling 대체·close code(1012 원장 재생성 포함) 처리는 common 클라이언트가 맡는다.
// 5. 배포에 ticket 비밀이 없으면(BFF `live_disabled`) WS를 접고 common `transport: "polling"`으로 원장을
//    `GET {ops}/live/events`(BFF 프록시, 관리자 세션 인증)로 읽어 같은 무효화를 이어 간다.

import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import {
  isOpsAccessDenied,
  useOpsLive,
  type OpsLivePollData,
  type OpsLiveState,
  type OpsLiveSubscription,
  type UseOpsLiveOptions,
} from "@kor-travel/ui/ops";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { subscribeAdminLogout } from "@/lib/admin-auth-events";

import { invalidateOpsDatasetQueries } from "./datasets";
import { publicUrlEnv } from "./env";
import { invalidateMapOps } from "./map-ops";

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
  constructor(readonly status: number) {
    super(status === 401 ? "ops live 로그인이 필요합니다." : "ops live 권한이 없습니다.");
    this.name = "OpsLiveAuthError";
  }
}

/** BFF에 ticket 비밀이 없거나 쓸 수 없다 — WS만 꺼지고 원장 polling(`transport: "polling"`)으로 돈다. */
class OpsLiveDisabledError extends Error {
  constructor() {
    super("ops live WebSocket이 이 배포에서 꺼져 있습니다(ticket 비밀 미설정) — REST 폴링으로 갱신합니다.");
    this.name = "OpsLiveDisabledError";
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
  // DB id(job·request·upload)는 원장 data에 소문자 UUID로 실린다(`uuid::text`) — URL의 대문자도 맞게 한다.
  // Dagster run id는 opaque라 그대로 둔다. 빈 id는 구독하지 않는다(필터 값이 비면 BAD_FILTER).
  const raw = (prefix: string) => topic.slice(prefix.length).trim();
  const id = (prefix: string) => raw(prefix).toLowerCase();
  if (topic.includes(":") && raw(topic.slice(0, topic.indexOf(":") + 1)) === "") return [];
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
    return [{ topic: "x.map.import_job", filter: { dagster_run_id: raw("dagster_run:") } }];
  }
  return [];
}

function canonicalTopicDependency(topics: readonly OpsLiveTopic[]): string {
  return JSON.stringify(Array.from(new Set(topics)).sort());
}

function topicsFromDependency(dependency: string): OpsLiveTopic[] {
  return JSON.parse(dependency) as OpsLiveTopic[];
}

type PlannedSubscription = LedgerSubscription & { name: string; logicals: OpsLiveTopic[] };

function filterKey(filter: Record<string, string> | undefined): string {
  if (!filter) return "";
  return JSON.stringify(Object.entries(filter).sort(([x], [y]) => (x < y ? -1 : x > y ? 1 : 0)));
}

/** FNV-1a 32bit — 구독 이름을 (topic, filter)에서 결정적으로 만든다. */
function shortHash(text: string): string {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i += 1) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}

/**
 * 논리 topic들을 원장 구독으로 모은다. 같은 (topic, filter)는 구독 하나로 합치고 그 이벤트가 무효화할 논리
 * topic을 모두 든다(예: `import_jobs`·`dagster_runs` → `x.map.import_job` 하나). 이름은 (topic, filter)의 해시라
 * filter가 바뀌면 새 이름(새 구독·새 since)이 된다 — 옛 이름을 다른 filter로 재사용하지 않는다.
 */
function planSubscriptions(topics: readonly OpsLiveTopic[]): PlannedSubscription[] {
  const byKey = new Map<string, PlannedSubscription>();
  for (const logical of topics) {
    for (const sub of ledgerSubscriptionsFor(logical)) {
      const key = `${sub.topic}|${filterKey(sub.filter)}`;
      const existing = byKey.get(key);
      if (existing) {
        if (!existing.logicals.includes(logical)) existing.logicals.push(logical);
      } else {
        byKey.set(key, { ...sub, name: `s${shortHash(key)}`, logicals: [logical] });
      }
    }
  }
  return [...byKey.values()];
}

async function fetchOpsLiveTicket(signal?: AbortSignal): Promise<string> {
  const response = await fetch(TICKET_PATH, {
    signal,
    method: "POST",
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (isOpsAccessDenied(response)) throw new OpsLiveAuthError(response.status);
  if (!response.ok) throw new Error(`ops live ticket 발급 실패 (${response.status})`);
  const body = (await response.json()) as { data?: { ticket?: unknown }; live_disabled?: unknown };
  if (body.live_disabled === true) throw new OpsLiveDisabledError();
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
  if (isOpsAccessDenied(response)) throw new OpsLiveAuthError(response.status);
  if (!response.ok) throw new Error(`ops live cursor 조회 실패 (${response.status})`);
  const body = (await response.json()) as { meta?: { live_cursor?: unknown; ledger_id?: unknown } };
  const since = body.meta?.live_cursor;
  if (typeof since !== "string" || !/^[0-9]+$/.test(since)) {
    throw new Error("ops live cursor 응답 형식이 올바르지 않습니다.");
  }
  return { since, ledgerId: typeof body.meta?.ledger_id === "string" ? body.meta.ledger_id : null };
}

async function pollOpsLive(subsParam: string, signal?: AbortSignal): Promise<OpsLivePollData> {
  const url = `${POLL_PATH}?subs=${encodeURIComponent(subsParam)}&max_events=500`;
  const response = await fetch(url, {
    signal,
    headers: { Accept: "application/json" },
    cache: "no-store",
    credentials: "same-origin",
  });
  if (isOpsAccessDenied(response)) throw new OpsLiveAuthError(response.status);
  if (!response.ok) throw new Error(`ops live polling 실패 (${response.status})`);
  const body = (await response.json()) as { data: OpsLivePollData };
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

/**
 * 이벤트발 무효화는 진행 중인 refetch를 끊지 않는다(`cancelRefetch: false`) — 적재 중 import job 진행 이벤트가
 * 몰려도 query가 끝나지 않는 고리가 생기지 않게 한다. 화면 코드의 직접 무효화는 그대로다.
 */
function nonCancellingClient(queryClient: QueryClient): QueryClient {
  return new Proxy(queryClient, {
    get(target, property, receiver) {
      if (property === "invalidateQueries") {
        return (filters?: Parameters<QueryClient["invalidateQueries"]>[0], options?: { cancelRefetch?: boolean; throwOnError?: boolean }) =>
          target.invalidateQueries(filters, { cancelRefetch: false, ...options });
      }
      return Reflect.get(target, property, receiver) as unknown;
    },
  });
}

// cursor 앞에서 시작된 첫 요청은 invalidateQueries만으로 취소되지 않을 수 있다.
function snapshotClient(queryClient: QueryClient): QueryClient {
  return new Proxy(queryClient, {
    get(target, property, receiver) {
      if (property === "invalidateQueries") {
        const invalidate: QueryClient["invalidateQueries"] = async (filters, options) => {
          await target.cancelQueries(filters);
          return target.invalidateQueries(filters, options);
        };
        return invalidate;
      }
      return Reflect.get(target, property, receiver) as unknown;
    },
  });
}

/** 논리 topic별 trailing throttle 창 — 그 사이 이벤트는 한 번의 무효화로 합친다(종전 2초 polling보다 빠르다). */
const INVALIDATION_WINDOW_MS = 500;
/** capabilities(cursor) 재시도 backoff. 얻기 전에는 WS를 열지 않는다(구독이 since 없이 매달리지 않게). */
const CURSOR_RETRY_MS = [1_000, 2_000, 5_000, 10_000, 30_000] as const;

function liveStatus(input: {
  browserSupportsWebSocket: boolean;
  loggedOut: boolean;
  liveDisabled: boolean;
  disabled: boolean;
  hasCursor: boolean;
  state: OpsLiveState;
}): { state: OpsLiveConnectionState; mode: OpsLiveMode } {
  let state: OpsLiveConnectionState;
  if (!input.browserSupportsWebSocket) state = "unavailable";
  else if (input.loggedOut) state = "unauthorized";
  else if (input.disabled) state = "disabled";
  // 배포에 ticket 비밀이 없다 — WS는 꺼지고 원장 polling(`transport: "polling"`)과 화면 REST polling으로 돈다.
  else if (input.liveDisabled) state = "polling";
  // cursor를 얻기 전에는 구독이 없다 — "실시간"으로 보이면 REST polling 대체가 꺼진다.
  else if (!input.hasCursor) state = "reconnecting";
  // 세션은 유효한데 WS ticket이 거절됐다(비밀 불일치 등) — 화면은 REST polling으로 살린다.
  else if (input.state === "unauthorized") state = "polling";
  else state = connectionState(input.state);
  return { state, mode: MODE_BY_STATE[state] };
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
  setLiveDisabled: (value: boolean) => void;
};

type KeyedCursor = LiveCursor & { key: string };

/**
 * 1·2: cursor를 읽고(구독 since) 그 **뒤** 화면 query를 다시 읽는다. 실패하면 backoff로 다시 읽는다. cursor는 읽을
 * 때의 topic 집합(`key`)에 묶는다 — topic이 바뀌면 새 cursor가 올 때까지 since를 주지 않는다(옛 cursor 재전송 방지).
 */
function useLiveCursor(
  enabled: boolean,
  key: string,
  invalidateAll: () => void,
  sink: LiveErrorSink,
): LiveCursor | null {
  const [cursor, setCursor] = useState<KeyedCursor | null>(null);
  const { setLastError, setLoggedOut } = sink;
  useEffect(() => {
    if (!enabled) return undefined;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async (attempt: number) => {
      try {
        const next = await fetchLiveCursor();
        if (cancelled) return;
        setCursor({ ...next, key });
        setLastError(null);
        invalidateAll();
      } catch (error) {
        if (cancelled) return;
        setLastError(errorText(error));
        if (error instanceof OpsLiveAuthError) {
          invalidateMapOps();
          setLoggedOut(true);
          return;
        }
        const delay = CURSOR_RETRY_MS[Math.min(attempt, CURSOR_RETRY_MS.length - 1)];
        timer = setTimeout(() => void load(attempt + 1), delay);
      }
    };
    void load(0);
    return () => {
      cancelled = true;
      if (timer !== null) clearTimeout(timer);
    };
  }, [enabled, key, invalidateAll, setLastError, setLoggedOut]);
  return enabled && cursor?.key === key ? cursor : null;
}

/** 논리 topic별 trailing throttle. 창 안의 이벤트·재전송 묶음은 무효화 한 번이다. */
function useThrottledInvalidation(
  queryClient: QueryClient,
  adapterRef: { current: OpsLiveInvalidationAdapter | undefined },
) {
  const pending = useRef(new Set<OpsLiveTopic>());
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current !== null) clearTimeout(timer.current);
    },
    [],
  );
  return useCallback(
    (logicals: readonly OpsLiveTopic[]) => {
      for (const logical of logicals) pending.current.add(logical);
      if (timer.current !== null) return;
      timer.current = setTimeout(() => {
        timer.current = null;
        const topics = [...pending.current];
        pending.current.clear();
        const client = nonCancellingClient(queryClient);
        for (const topic of topics) invalidateLiveTopic(client, topic, adapterRef.current);
      }, INVALIDATION_WINDOW_MS);
    },
    [queryClient, adapterRef],
  );
}

function useLiveHandlers(
  planned: readonly PlannedSubscription[],
  invalidate: (logicals: readonly OpsLiveTopic[]) => void,
  restartCursor: () => void,
  sink: LiveErrorSink,
) {
  const { setLastError, setLoggedOut, setLiveDisabled } = sink;
  const logicalsByName = useMemo(
    () => new Map(planned.map((sub) => [sub.name, sub.logicals] as const)),
    [planned],
  );
  const invalidateByName = useCallback(
    (name: string) => {
      const logicals = logicalsByName.get(name);
      if (logicals) invalidate(logicals);
    },
    [logicalsByName, invalidate],
  );
  const onReset = useCallback(
    (_name: string, reason: string) => {
      if (reason.startsWith("error:")) {
        // 서버가 구독을 거절했다(권한·필터) — 그대로 다시 부르면 같은 거절이 반복된다.
        setLastError(`ops live 구독 거절: ${reason.slice("error:".length)}`);
        return;
      }
      // 구독을 잠시 내려 cursor 로더의 backoff·cleanup을 초기 연결과 동일하게 쓴다.
      restartCursor();
    },
    [restartCursor, setLastError],
  );
  const getTicket = useCallback(async (signal?: AbortSignal) => {
    try {
      return await fetchOpsLiveTicket(signal);
    } catch (error) {
      if (signal?.aborted) throw error;
      if (error instanceof OpsLiveAuthError) setLoggedOut(true);
      if (error instanceof OpsLiveDisabledError) setLiveDisabled(true);
      setLastError(errorText(error));
      throw error;
    }
  }, [setLastError, setLoggedOut, setLiveDisabled]);
  // 원장 polling(WS 대체·`transport: "polling"`) — 세션이 끝났으면 재시도하지 않고 로그인 필요로 둔다.
  const poll = useCallback(
    async (subsParam: string, signal?: AbortSignal) => {
      try {
        return await pollOpsLive(subsParam, signal);
      } catch (error) {
        if (signal?.aborted) throw error;
        if (error instanceof OpsLiveAuthError) setLoggedOut(true);
        setLastError(errorText(error));
        throw error;
      }
    },
    [setLastError, setLoggedOut],
  );
  return { onEvent: invalidateByName, onReset, getTicket, poll };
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
  const [liveDisabled, setLiveDisabled] = useState(false);
  const [cursorEpoch, setCursorEpoch] = useState(0);
  const restartCursor = useCallback(() => setCursorEpoch((value) => value + 1), []);
  const sink = useMemo(() => ({ setLastError, setLoggedOut, setLiveDisabled }), []);
  const disabled = !enabled || OPS_LIVE_DISABLED || planned.length === 0;
  const wanted = !disabled && !loggedOut;
  // WS를 쓸 수 없으면(배포에 ticket 비밀 없음·브라우저 WebSocket 없음) common polling 전용 transport로 원장을
  // 읽는다 — 같은 cursor·구독·무효화이고 WS 재시도만 없다.
  const pollingOnly = liveDisabled || !browserSupportsWebSocket;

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
    const client = snapshotClient(queryClient);
    for (const topic of stableTopics) invalidateLiveTopic(client, topic, adapterRef.current);
  }, [queryClient, stableTopics]);
  const cursor = useLiveCursor(wanted, `${cursorEpoch}:${topicDependency}`, invalidateAll, sink);
  const subs = useMemo<OpsLiveSubscription[]>(
    () =>
      cursor === null
        ? []
        : planned.map((sub) => ({
            name: sub.name,
            topic: sub.topic,
            filter: sub.filter ?? null,
            since: cursor.since,
            ledgerId: cursor.ledgerId,
            durable: true,
          })),
    [planned, cursor],
  );
  const invalidate = useThrottledInvalidation(queryClient, adapterRef);
  const { getTicket, ...handlers } = useLiveHandlers(planned, invalidate, restartCursor, sink);
  const url = useMemo(() => buildOpsLiveUrl(), []);
  const common = {
    ...handlers,
    onDenied: invalidateMapOps,
    subs,
    // cursor를 얻기 전에는 연결하지 않는다 — since 없는 원장 구독은 보내지지 않고 상태만 "실시간"이 된다.
    enabled: wanted && cursor !== null,
  };
  const options: UseOpsLiveOptions = pollingOnly
    ? { ...common, transport: "polling" }
    : { ...common, url, getTicket };
  const live = useOpsLive(options);
  const status = liveStatus({
    browserSupportsWebSocket,
    loggedOut,
    liveDisabled,
    disabled,
    hasCursor: cursor !== null,
    state: live.state,
  });
  return { ...status, lastError, topics: stableTopics, lastEventAt: live.lastEventAt };
}

/** 공용 탐색기의 스냅샷 cursor를 그대로 이어 쓰는 운영 로그 채널. */
export function useMapLogLive(
  options: Pick<UseOpsLiveOptions, "subs" | "onEvent" | "onReset" | "enabled">,
) {
  const [pollingOnly, setPollingOnly] = useState(false);
  const getTicket = async (signal?: AbortSignal) => {
    try {
      return await fetchOpsLiveTicket(signal);
    } catch (error) {
      if (!signal?.aborted && error instanceof OpsLiveDisabledError) setPollingOnly(true);
      throw error;
    }
  };
  // 로그아웃은 상위 MapOpsSession이 처리한다. 구독·ticket·폴링 거절도 같은 화면을 폐기한다.
  const common = {
    ...options,
    enabled: options.enabled && !OPS_LIVE_DISABLED,
    onDenied: invalidateMapOps,
    poll: pollOpsLive,
  };
  return useOpsLive(
    pollingOnly || (typeof window !== "undefined" && !("WebSocket" in window))
      ? { ...common, transport: "polling" }
      : { ...common, url: buildOpsLiveUrl(), getTicket },
  );
}
