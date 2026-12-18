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

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({ body: JSON.stringify(body), contentType: "application/json", status });
}

async function mockOps(page: Page, seen: string[]) {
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
          actions: ["request.create", "request.cancel", "request.dispatch", "schedule.set_cron",
            "schedule.clear_cron", "dataset.refresh", "dataset.policy_update", "x.map.dataset_preview"],
        },
        meta: META,
      });
    }
    if (path === "/v1/ops/work-items") {
      return fulfillJson(route, { data: { items: [WORK_ITEM] }, meta: { ...META, page: { page_size: 50, next_cursor: null } } });
    }
    if (path === `/v1/ops/work-items/update_request/${REQUEST_ID}`) {
      return fulfillJson(route, { data: { item: WORK_ITEM, members: [], related: [], events: [] }, meta: META });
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
            allowed_actions: [{ action: "schedule.set_cron", tier: 2, params: [{ name: "cron", label: "cron", kind: "cron", required: true }] }],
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
    await installInertOpsLiveWebSocket(page);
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
    expect(seen).toContain("GET /v1/ops/dagster/schedules");
  });

  test("데이터셋 신선도는 ?dataset= 로 상세를 연다", async ({ page }) => {
    await page.goto(`/ops/datasets?dataset=${encodeURIComponent(DATASET_KEY)}`);
    await expect(page.getByTestId("ops-datasets-freshness")).toBeVisible();
    expect(seen).toContain("GET /v1/ops/freshness/datasets");
  });
});
