import { expect, type Page, type Route, test } from "@playwright/test";

import { bffApiPath } from "./bff-api-path";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * `/ops/pipeline`·`/ops/datasets` — 공용 운영 화면(parity §3.2·§3.3) route-mocked smoke.
 *
 * 몸체는 공용 계약(`/v1/ops/work-items*`·`/v1/ops/dagster/schedules`·`/v1/ops/freshness/datasets*`·
 * `/v1/ops/actions*`)이고 화면은 `@kor-travel/ui/ops`의 `WorkItemList`·`WorkItemDetail`·`ScheduleBoard`·
 * `DatasetFreshness`·`DatasetDetail`이 그린다. 세부 동작(확인 대화·결과 5종·명세 입력)은 공용 UI 시험이
 * 정본이고 여기서는 Map 배선(경로·URL deep link·선택·권한 필터)만 본다.
 */

const GENERATED = "2026-12-17T12:00:00+09:00";
const META = { request_id: "e2e", duration_ms: 1, generated_at: GENERATED };
const REQUEST_ID = "22222222-2222-4222-8222-222222222222";
const DATASET_KEY = "7|attractions_refresh|dataset_wide";

const WORK_ITEM = {
  kind: "update_request",
  item_id: REQUEST_ID,
  label: "갱신 요청 · provider_dataset",
  status: "queued",
  created_at: GENERATED,
  actor: "admin",
  priority: 50,
  dimensions: [{ key: "provider", label: "provider", value: "kto" }],
  allowed_actions: [
    { action: "request.cancel", tier: 2 },
    { action: "request.dispatch", tier: 1 },
  ],
};

const DATASET = {
  dataset_key: DATASET_KEY,
  label: "관광지",
  state: "stale",
  flags: { quarantined: false, cooldown: false, quota_exhausted: false },
  policy: { revision: 3, expected_interval_ms: 3_600_000, sla_ms: 7_200_000, enabled: true, summary: "targeted=follow_system" },
  actual: { last_success_at: GENERATED, last_attempt_at: GENERATED, observed_interval_p50_ms: null },
  consecutive_failures: 0,
  cooldown_until: null,
  quota: null,
  completeness: null,
  allowed_actions: [{ action: "dataset.refresh", tier: 1 }, { action: "dataset.refresh", tier: 1, dry_run: true }],
  dimensions: [
    { key: "provider", label: "provider", value: "kto" },
    { key: "dataset", label: "dataset", value: "attractions" },
  ],
  schedule_names: [],
};

async function fulfillJson(route: Route, body: unknown, status = 200, contentType = "application/json") {
  await route.fulfill({ body: JSON.stringify(body), contentType, status });
}

type MockOptions = {
  /** `GET /v1/ops/capabilities`의 actions(조회 전용 세션은 빈 목록). */
  actions?: string[];
  /** 작업 행 동작(기본: 취소 tier 2·지금 실행 tier 0). */
  workItemActions?: Array<Record<string, unknown>>;
  /** 스케줄 대상 이력 행. */
  history?: Array<Record<string, unknown>>;
  /** 쓰기 요청 본문을 모은다(`POST /v1/ops/actions*`). */
  posts?: Array<{ path: string; body: unknown; idempotencyKey: string | null }>;
  /** 쓰기 요청을 이 `reason_code`로 막는다(409 problem+json). 기본은 접수. */
  blockedCode?: string;
};

const ALL_ACTIONS = ["request.create", "request.cancel", "request.dispatch", "schedule.set_cron",
  "schedule.clear_cron", "dataset.refresh", "dataset.policy_update", "x.map.dataset_preview"];

async function mockOps(page: Page, seen: string[], options: MockOptions = {}) {
  const workItem = { ...WORK_ITEM, allowed_actions: options.workItemActions ?? WORK_ITEM.allowed_actions };
  await page.route("**/api/proxy/v1/**", async (route) => {
    const request = route.request();
    const path = bffApiPath(request.url());
    seen.push(`${request.method()} ${path}`);
    if (path === "/v1/ops/capabilities") {
      return fulfillJson(route, {
        data: {
          ops_contract: 1,
          capabilities: ["dagster", "datasets", "work_items", "live"],
          topics: [],
          actions: options.actions ?? ALL_ACTIONS,
        },
        meta: META,
      });
    }
    if (request.method() === "POST" && path.startsWith("/v1/ops/actions")) {
      options.posts?.push({ path, body: request.postDataJSON(), idempotencyKey: request.headers()["idempotency-key"] ?? null });
      if (options.blockedCode) {
        return fulfillJson(route, {
          type: "about:blank", title: "동작을 지금 할 수 없습니다.", status: 409, code: options.blockedCode,
          detail: `동작을 지금 할 수 없습니다. (${options.blockedCode})`, result: "blocked",
          request_id: "e2e", action_id: "44444444-4444-4444-8444-444444444444",
        }, 409, "application/problem+json");
      }
      return fulfillJson(route, { data: { result: "accepted", reason_code: null, effect: null }, meta: META });
    }
    if (path === "/v1/ops/work-items") {
      return fulfillJson(route, { data: { items: [workItem] }, meta: { ...META, page: { page_size: 50, next_cursor: null } } });
    }
    if (path === `/v1/ops/work-items/update_request/${REQUEST_ID}`) {
      return fulfillJson(route, { data: { item: workItem, members: [], related: [], events: [] }, meta: META });
    }
    if (path === "/v1/ops/actions" && options.history) {
      return fulfillJson(route, { data: { items: options.history }, meta: { ...META, page: { page_size: 20, next_cursor: null } } });
    }
    if (path === `/v1/ops/work-items/update_request/${REQUEST_ID}/events` || path === "/v1/ops/actions") {
      return fulfillJson(route, { data: { items: [] }, meta: { ...META, page: { page_size: 20, next_cursor: null } } });
    }
    if (path === "/v1/ops/pipeline/request-actions") {
      return fulfillJson(route, {
        data: { items: [{ action: "request.create", tier: 1, target: { kind: "work_item", id: "update_request" }, params: [] }] },
        meta: META,
      });
    }
    if (path === "/v1/ops/dagster/schedules") {
      return fulfillJson(route, {
        data: {
          items: [{
            name: "daily", kind: "schedule", job_key: "map:sync", code_location: "map", repository: "repo",
            status: "RUNNING", default_status: "STOPPED", cron: "0 1 * * *", timezone: "Asia/Seoul",
            flags: { override: true, overdue: false }, holds: [], last_tick: null, next_tick_at: null,
            src_ver: "x", default_cron: "0 1 * * *", override_cron: null, override_effective: null,
            allowed_actions: [{ action: "schedule.stop", tier: 1 }],
          }],
        },
        meta: META,
      });
    }
    if (path === "/v1/ops/freshness/datasets") {
      return fulfillJson(route, { data: { items: [DATASET] }, meta: META });
    }
    if (path === `/v1/ops/freshness/datasets/${encodeURIComponent(DATASET_KEY)}` || path === `/v1/ops/freshness/datasets/${DATASET_KEY}`) {
      return fulfillJson(route, { data: { item: DATASET, scopes: [], recent_work_items: [], recent_events: [], policy_document: null }, meta: META });
    }
    return fulfillJson(route, { title: "not mocked", status: 404, code: "NOT_FOUND", request_id: "e2e" }, 404);
  });
}

test.describe("공용 운영 화면 배선", () => {
  const seen: string[] = [];
  test.beforeEach(async ({ page }) => {
    seen.length = 0;
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await mockOps(page, seen);
  });

  test("실행 타임라인은 공용 작업 목록을 그리고 ?execution= 로 상세를 연다", async ({ page }) => {
    await page.goto(`/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    await expect(page.locator(`[data-work-item-key="update_request:${REQUEST_ID}"]`)).toBeVisible();
    await expect(page.getByTestId("pipeline-work-item-detail")).toBeVisible();
    expect(seen).toContain(`GET /v1/ops/work-items/update_request/${REQUEST_ID}`);
    expect(seen.some((entry) => entry.startsWith("GET /v1/ops/actions"))).toBe(true);
  });

  test("스케줄 탭은 공용 스케줄 보드와 고른 대상의 동작 이력을 그린다", async ({ page }) => {
    await page.goto("/ops/pipeline?tab=schedules&schedule=daily");
    await expect(page.getByTestId("schedule-action-history")).toBeVisible();
    // 이력은 URL에서 바로 그려지고 보드는 권한 확인 뒤 따로 읽는다 — 행이 보일 때까지 기다린다(부하에서 flaky).
    await expect(page.locator('[data-schedule-key="schedule:daily"]')).toBeVisible();
    expect(seen).toContain("GET /v1/ops/dagster/schedules");
  });

  test("데이터셋 신선도는 ?dataset= 로 상세를 연다", async ({ page }) => {
    await page.goto(`/ops/datasets?dataset=${encodeURIComponent(DATASET_KEY)}`);
    await expect(page.getByTestId("ops-datasets-freshness")).toBeVisible();
    await expect(page.locator(`tr[data-dataset-key="${DATASET_KEY}"]`)).toBeVisible();
    expect(seen).toContain("GET /v1/ops/freshness/datasets");
  });
});

test.describe("공용 운영 화면 쓰기 배선", () => {
  const seen: string[] = [];
  test.beforeEach(async ({ page }) => {
    seen.length = 0;
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
  });

  test("작업 상세의 '지금 실행'(tier 0)은 공용 동작 요청 하나를 멱등 키와 함께 보낸다", async ({ page }) => {
    const posts: NonNullable<MockOptions["posts"]> = [];
    await mockOps(page, seen, {
      posts,
      workItemActions: [{ action: "request.cancel", tier: 2 }, { action: "request.dispatch", tier: 0 }],
    });
    await page.goto(`/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    const detail = page.getByTestId("pipeline-work-item-detail");
    await detail.getByRole("button", { name: "지금 실행" }).click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].path).toBe("/v1/ops/actions");
    expect(posts[0].body).toMatchObject({ action: "request.dispatch", target: { id: REQUEST_ID } });
    expect(posts[0].idempotencyKey).toMatch(/^[0-9a-f-]{36}$/i);
  });

  test("작업 취소(tier 2)는 사유를 받아 request.cancel로 보낸다", async ({ page }) => {
    const posts: NonNullable<MockOptions["posts"]> = [];
    await mockOps(page, seen, { posts });
    await page.goto(`/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    const detail = page.getByTestId("pipeline-work-item-detail");
    await detail.getByRole("button", { name: "작업 취소" }).click();
    const dialog = page.getByRole("alertdialog");
    await dialog.getByLabel(/사유/).fill("e2e 취소 사유 확인");
    await dialog.locator('button[data-slot="alert-dialog-action"]').click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].body).toMatchObject({
      action: "request.cancel",
      target: { id: REQUEST_ID },
      reason: "e2e 취소 사유 확인",
    });
  });

  test("이미 끝난 작업을 취소하면 끝난 실행이라고 알린다", async ({ page }) => {
    const posts: NonNullable<MockOptions["posts"]> = [];
    await mockOps(page, seen, { posts, blockedCode: "NOT_RUNNING" });
    await page.goto(`/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    const detail = page.getByTestId("pipeline-work-item-detail");
    await expect(detail.getByRole("button", { name: "작업 취소" })).toBeVisible();
    await expect(detail.getByText("이미 끝난 실행입니다.")).toHaveCount(0);
    await detail.getByRole("button", { name: "작업 취소" }).click();
    const dialog = page.getByRole("alertdialog");
    await dialog.getByLabel(/사유/).fill("끝난 작업 취소 확인");
    await dialog.locator('button[data-slot="alert-dialog-action"]').click();
    await expect(detail.getByText("이미 끝난 실행입니다.")).toBeVisible();
    expect(posts).toHaveLength(1);
    expect(posts[0].body).toMatchObject({ action: "request.cancel", target: { id: REQUEST_ID } });
  });

  test("조회 전용 세션(capabilities actions 비어 있음)은 작업 행 동작을 그리지 않는다", async ({ page }) => {
    await mockOps(page, seen, { actions: [] });
    await page.goto(`/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    const detail = page.getByTestId("pipeline-work-item-detail");
    await expect(detail.getByRole("heading", { level: 2 })).toBeVisible();
    await expect(detail.getByRole("button", { name: "지금 실행" })).toHaveCount(0);
    await expect(detail.getByRole("button", { name: "작업 취소" })).toHaveCount(0);
  });

  test("동작 이력의 결과 미상 행은 운영자 확정 본문(resolution·reason)만 resolve로 보낸다", async ({ page }) => {
    const posts: NonNullable<MockOptions["posts"]> = [];
    const actionId = "33333333-3333-4333-8333-333333333333";
    await mockOps(page, seen, {
      posts,
      history: [{
        action: "schedule.set_cron", action_id: actionId, actor: "admin", attempt: 1,
        created_at: GENERATED, updated_at: GENERATED, result: "unknown", state: "done", tier: 2,
        target: { kind: "schedule", id: "daily" }, reason: "이전 변경", reason_code: null, resolved_by: null,
      }],
    });
    await page.goto("/ops/pipeline?tab=schedules&schedule=daily");
    const history = page.getByTestId("schedule-action-history");
    await history.getByRole("button", { name: "결과 확인 처리" }).click();
    const dialog = page.getByRole("alertdialog");
    await dialog.getByLabel("확인 결과").selectOption("not_applied");
    await dialog.getByLabel(/확인 근거/).fill("Dagster에서 override 없음 확인");
    await dialog.getByRole("button", { name: "기록하고 확정" }).click();
    await expect.poll(() => posts.length).toBe(1);
    expect(posts[0].path).toBe(`/v1/ops/actions/${actionId}/resolve`);
    expect(posts[0].body).toEqual({ resolution: "not_applied", reason: "Dagster에서 override 없음 확인", actor: "admin" });
  });
});
