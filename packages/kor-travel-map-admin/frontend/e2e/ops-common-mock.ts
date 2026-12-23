import { type Page, type Route } from "@playwright/test";

import { bffApiPath } from "./bff-api-path";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * 공용 운영 화면(`/ops/pipeline`·`/ops/datasets`, parity §3.2·§3.3) route-mocked 공통 mock.
 *
 * 몸체는 공용 계약(`/v1/ops/work-items*`·`/v1/ops/dagster/schedules`·`/v1/ops/freshness/datasets*`·
 * `/v1/ops/actions*`)과 Map 고유 읽기(`/v1/ops/pipeline/overview`·`/v1/ops/pipeline/events`·
 * `/v1/ops/pipeline/request-actions`)다. 모든 호출은 브라우저 계층에서 가로챈다(BFF 도달 전). 시험은
 * 응답 함수를 바꿔 끼우고, 받은 GET query·POST 본문·멱등 키를 `state`에서 읽는다.
 */

export const GENERATED = "2026-12-17T03:00:00.000Z";
export const META = { request_id: "e2e-ops", duration_ms: 1, generated_at: GENERATED };

export const ALL_ACTIONS = [
  "request.create", "request.cancel", "request.dispatch",
  "schedule.start", "schedule.stop", "schedule.set_cron", "schedule.clear_cron", "job.launch",
  "sensor.start", "sensor.stop",
  "dataset.refresh", "dataset.policy_update", "x.map.dataset_preview",
];

export type JsonReply = { status?: number; body: unknown; headers?: Record<string, string> };
export type ActionPost = { path: string; body: Record<string, unknown>; idempotencyKey: string | null };

export type OpsMockState = {
  /** `GET /v1/ops/capabilities`의 actions(조회 전용 세션은 빈 목록). */
  actions: string[];
  capabilities: string[];
  /** 경로별 GET query(시간 순). */
  queries: Map<string, URLSearchParams[]>;
  posts: ActionPost[];
  /** 매 요청 응답을 고른다. 돌려주지 않으면(undefined) 기본 응답. */
  overview: () => JsonReply;
  workItems: (query: URLSearchParams) => JsonReply;
  workItemDetail: (kind: string, id: string) => JsonReply;
  workItemEvents: (kind: string, id: string, query: URLSearchParams) => JsonReply;
  pipelineEvents: (query: URLSearchParams) => JsonReply;
  requestActions: () => JsonReply;
  schedules: () => JsonReply;
  /** `GET /v1/ops/collections*`(수집 일정). `path`는 `/v1/ops/collections` 뒤의 나머지. */
  collections: (path: string, query: URLSearchParams) => JsonReply;
  history: (query: URLSearchParams) => JsonReply;
  datasets: () => JsonReply;
  datasetDetail: (key: string) => JsonReply;
  /** `POST /v1/ops/actions`(동작 하나). 기본은 accepted. */
  runAction: (post: ActionPost) => JsonReply;
  /** `GET /v1/ops/actions/{id}`(결과 확인). */
  checkAction: (actionId: string) => JsonReply;
  /** `POST /v1/ops/actions/{id}/resolve`. */
  resolveAction: (actionId: string, body: Record<string, unknown>) => JsonReply;
};

export function ok(data: unknown, meta: Record<string, unknown> = {}): JsonReply {
  return { body: { data, meta: { ...META, ...meta } } };
}

export function pageOf(items: unknown[], nextCursor: string | null = null, pageSize = 50): JsonReply {
  return ok({ items }, { page: { page_size: pageSize, next_cursor: nextCursor } });
}

export function problem(status: number, code: string, extra: Record<string, unknown> = {}): JsonReply {
  return { status, body: { type: "about:blank", title: code, status, code, request_id: "e2e-ops", ...extra } };
}

export function outcome(post: ActionPost, result: string, extra: Record<string, unknown> = {}): JsonReply {
  return ok({
    action: post.body.action,
    action_id: post.idempotencyKey,
    target: post.body.target,
    result,
    reason_code: null,
    effect: null,
    ...extra,
  });
}

export const REQUEST_ID = "22222222-2222-4222-8222-222222222222";
export const OTHER_REQUEST_ID = "44444444-4444-4444-8444-444444444444";
export const IMPORT_JOB_ID = "11111111-1111-4111-8111-111111111111";
export const RUN_ID = "abcdef01-2345-4678-89ab-cdef01234567";
export const SCHEDULE_NAME = "feature_notice_transport_highway_incidents_hourly_schedule";
export const QUEUE_SENSOR = "feature_update_request_queue_sensor";

export function workItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    kind: "update_request",
    item_id: REQUEST_ID,
    label: "갱신 요청 · 고속도로 돌발",
    status: "queued",
    created_at: "2026-12-17T02:50:00.000Z",
    actor: "admin",
    priority: 50,
    summary: "provider_dataset 범위 갱신",
    dimensions: [
      { key: "provider", label: "provider", value: "kor-travel-transport" },
      { key: "dataset", label: "dataset", value: "transport_highway_incidents" },
    ],
    allowed_actions: [
      { action: "request.cancel", tier: 2, dry_run: false },
      { action: "request.dispatch", tier: 1, dry_run: false },
    ],
    ...overrides,
  };
}

export function workItemDetail(item: Record<string, unknown>, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return { item, members: [], related: [], events: [], payload: null, ...extra };
}

export function opsEvent(index: number, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    log_id: `log-${index}`,
    at: `2026-12-17T02:5${index % 10}:00.000Z`,
    level: "INFO",
    event: "provider.page",
    step_key: null,
    message: `이벤트 ${index}`,
    ...overrides,
  };
}

export function overview(options: {
  queueSensorStatus?: string | null;
  queueSensorPresent?: boolean;
  dagsterStatus?: "ok" | "unavailable" | "error";
  operationsByStatus?: Record<string, number>;
  failed24h?: number;
} = {}): Record<string, unknown> {
  const dagsterStatus = options.dagsterStatus ?? "ok";
  const sensors: Array<Record<string, unknown>> = [];
  if (options.queueSensorPresent !== false) {
    sensors.push({
      name: QUEUE_SENSOR,
      status: options.queueSensorStatus === undefined ? "RUNNING" : options.queueSensorStatus,
      recent_ticks: [],
    });
  }
  sensors.push({ name: "feature_update_request_failure_sensor", status: "RUNNING", recent_ticks: [] });
  return {
    checked_at: GENERATED,
    dagster: {
      status: dagsterStatus,
      dagster_url: "http://dagster.example:12702",
      graphql_url: "http://dagster.example:12702/graphql",
      version: "1.13.7",
      run_counts: { SUCCESS: 4, FAILURE: 1 },
      recent_runs: [],
      schedule_count: 3,
      sensor_count: sensors.length,
      sensors,
      errors: dagsterStatus === "ok" ? [] : ["dagster down"],
    },
    operations_by_status: options.operationsByStatus ?? { queued: 2, running: 1, done: 7, failed: 3 },
    active_operations: 3,
    failed_operations_24h: options.failed24h ?? 3,
  };
}

export function scheduleItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    name: SCHEDULE_NAME,
    kind: "schedule",
    job_key: "map:feature_notice_transport_job",
    code_location: "map",
    repository: "__repository__",
    status: "RUNNING",
    default_status: "RUNNING",
    cron: "0 * * * *",
    timezone: "Asia/Seoul",
    flags: { override: false, overdue: false },
    holds: [],
    last_tick: null,
    next_tick_at: null,
    src_ver: "e2e",
    default_cron: "0 * * * *",
    override_cron: null,
    override_effective: null,
    allowed_actions: [
      { action: "schedule.stop", tier: 1, dry_run: false },
      { action: "job.launch", tier: 1, dry_run: false },
    ],
    ...overrides,
  };
}

export const DATASET_KEY = "101|krex_refresh|dataset_wide";
export const OTHER_DATASET_KEY = "202|*|target_grids";

export function datasetItem(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    dataset_key: DATASET_KEY,
    label: "고속도로 돌발",
    state: "stale",
    flags: { quarantined: false, cooldown: false, quota_exhausted: false },
    policy: { revision: 3, expected_interval_ms: 3_600_000, sla_ms: 7_200_000, enabled: true, summary: "targeted=follow_system" },
    actual: { last_success_at: "2026-12-17T00:00:00.000Z", last_attempt_at: "2026-12-17T01:00:00.000Z", observed_interval_p50_ms: null },
    consecutive_failures: 0,
    cooldown_until: null,
    quota: null,
    completeness: null,
    issues: null,
    allowed_actions: [
      { action: "dataset.refresh", tier: 1, dry_run: false },
      { action: "dataset.refresh", tier: 1, dry_run: true },
      {
        action: "dataset.policy_update", tier: 1, dry_run: false,
      },
      { action: "x.map.dataset_preview", tier: 0, dry_run: true },
    ],
    dimensions: [
      { key: "provider", label: "provider", value: "kor-travel-transport" },
      { key: "dataset", label: "dataset", value: "transport_highway_incidents" },
      { key: "sync_scope", label: "범위", value: "dataset_wide" },
      { key: "operation", label: "operation", value: "krex_refresh" },
    ],
    schedule_names: [],
    ...overrides,
  };
}

export function datasetDetail(item: Record<string, unknown>, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return { item, scopes: [], recent_work_items: [], recent_events: [], policy_document: null, ...extra };
}

export const POLICY_FIELDS = [
  { name: "expected_interval_minutes", label: "기대 주기(분)", kind: "integer", required: true, min: 1 },
  { name: "sla_minutes", label: "SLA(분)", kind: "integer", required: true, min: 1 },
  { name: "enabled", label: "정책 사용", kind: "boolean", required: false },
];

export function policyDocument(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    editable: true,
    revision: "3",
    updated_at: "2026-12-16T00:00:00.000Z",
    fields: POLICY_FIELDS,
    values: { expected_interval_minutes: 60, sla_minutes: 120, enabled: true },
    ...overrides,
  };
}

async function reply(route: Route, response: JsonReply) {
  const status = response.status ?? 200;
  await route.fulfill({
    status,
    contentType: status >= 400 ? "application/problem+json" : "application/json",
    headers: response.headers,
    body: JSON.stringify(response.body),
  });
}

function record(state: OpsMockState, path: string, query: URLSearchParams) {
  const list = state.queries.get(path) ?? [];
  list.push(query);
  state.queries.set(path, list);
}

/** 기본 응답을 깔고 route를 건다. `overrides`로 시험별 응답 함수를 바꾼다(나중에 `state`를 직접 바꿔도 된다). */
export async function installOpsMock(page: Page, overrides: Partial<OpsMockState> = {}): Promise<OpsMockState> {
  const state: OpsMockState = {
    actions: ALL_ACTIONS,
    capabilities: ["overview", "dagster", "datasets", "resources", "calls", "logs", "work_items", "live"],
    queries: new Map(),
    posts: [],
    overview: () => ok(overview()),
    workItems: () => pageOf([workItem()]),
    workItemDetail: (kind, id) => ok(workItemDetail(workItem({ kind, item_id: id }))),
    workItemEvents: () => pageOf([], null, 20),
    pipelineEvents: () => ok({ items: [] }, { page: { page_size: 50, next_cursor: null } }),
    requestActions: () => ok({ items: [] }),
    schedules: () => ok({ items: [scheduleItem()] }),
    collections: () => problem(404, "NOT_FOUND", { title: "not mocked" }),
    history: () => pageOf([], null, 20),
    datasets: () => ok({ items: [datasetItem()] }),
    datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }))),
    runAction: (post) => outcome(post, "accepted"),
    checkAction: (actionId) => ok({ action: "unknown", action_id: actionId, target: { kind: "x", id: "x" }, result: "accepted", reason_code: null, effect: null }),
    resolveAction: (actionId) => ok({ action: "resolve", action_id: actionId, target: { kind: "x", id: "x" }, result: "accepted", reason_code: null, effect: null }),
    ...overrides,
  };
  // capabilities는 아래 route가 답한다 — 기본 스텁(mockCapabilities false)은 그 fetch를 끝내지 않아 운영 세션이
  // "세션과 권한을 확인하고 있습니다"에 멈춘다.
  await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
  await page.route("**/api/proxy/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = bffApiPath(request.url());
    const method = request.method();
    if (method === "GET") record(state, path, url.searchParams);
    if (path === "/v1/ops/capabilities") {
      return reply(route, ok({ ops_contract: 1, capabilities: state.capabilities, topics: [], actions: state.actions }));
    }
    if (method === "POST" && path === "/v1/ops/actions") {
      const post: ActionPost = {
        path,
        body: request.postDataJSON() as Record<string, unknown>,
        idempotencyKey: request.headers()["idempotency-key"] ?? null,
      };
      state.posts.push(post);
      return reply(route, state.runAction(post));
    }
    const resolveMatch = /^\/v1\/ops\/actions\/([^/]+)\/resolve$/.exec(path);
    if (method === "POST" && resolveMatch) {
      const body = request.postDataJSON() as Record<string, unknown>;
      state.posts.push({ path, body, idempotencyKey: request.headers()["idempotency-key"] ?? null });
      return reply(route, state.resolveAction(decodeURIComponent(resolveMatch[1] ?? ""), body));
    }
    const checkMatch = /^\/v1\/ops\/actions\/([^/]+)$/.exec(path);
    if (method === "GET" && checkMatch) return reply(route, state.checkAction(decodeURIComponent(checkMatch[1] ?? "")));
    if (method === "GET" && path === "/v1/ops/actions") return reply(route, state.history(url.searchParams));
    if (path === "/v1/ops/pipeline/overview") return reply(route, state.overview());
    if (path === "/v1/ops/pipeline/events") return reply(route, state.pipelineEvents(url.searchParams));
    if (path === "/v1/ops/pipeline/request-actions") return reply(route, state.requestActions());
    if (path === "/v1/ops/work-items") return reply(route, state.workItems(url.searchParams));
    const eventsMatch = /^\/v1\/ops\/work-items\/([^/]+)\/([^/]+)\/events$/.exec(path);
    if (eventsMatch) {
      return reply(route, state.workItemEvents(eventsMatch[1] ?? "", decodeURIComponent(eventsMatch[2] ?? ""), url.searchParams));
    }
    const detailMatch = /^\/v1\/ops\/work-items\/([^/]+)\/([^/]+)$/.exec(path);
    if (detailMatch) return reply(route, state.workItemDetail(detailMatch[1] ?? "", decodeURIComponent(detailMatch[2] ?? "")));
    if (path === "/v1/ops/dagster/schedules") return reply(route, state.schedules());
    if (method === "GET" && /^\/v1\/ops\/collections(\/|$)/.test(path)) {
      return reply(route, state.collections(path.slice("/v1/ops/collections".length), url.searchParams));
    }
    if (path === "/v1/ops/freshness/datasets") return reply(route, state.datasets());
    const datasetMatch = /^\/v1\/ops\/freshness\/datasets\/(.+)$/.exec(path);
    if (datasetMatch) return reply(route, state.datasetDetail(decodeURIComponent(datasetMatch[1] ?? "")));
    return reply(route, problem(404, "NOT_FOUND", { title: "not mocked" }));
  });
  return state;
}

/** 마지막으로 받은 GET query(경로별). */
export function lastQuery(state: OpsMockState, path: string): URLSearchParams | undefined {
  return state.queries.get(path)?.at(-1);
}

export function queryCount(state: OpsMockState, path: string): number {
  return state.queries.get(path)?.length ?? 0;
}
