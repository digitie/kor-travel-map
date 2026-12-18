import { expect, type Page, test } from "@playwright/test";

import {
  type ActionPost,
  type OpsMockState,
  GENERATED,
  IMPORT_JOB_ID,
  OTHER_REQUEST_ID,
  QUEUE_SENSOR,
  REQUEST_ID,
  RUN_ID,
  SCHEDULE_NAME,
  installOpsMock,
  lastQuery,
  ok,
  opsEvent,
  outcome,
  overview,
  pageOf,
  problem,
  queryCount,
  scheduleItem,
  workItem,
  workItemDetail,
} from "./ops-common-mock";

/**
 * `/ops/pipeline` — 공용 운영 화면(parity §3.2, `WorkItemList`·`WorkItemDetail`·`ScheduleBoard`·`ActionHistory`)
 * 위에서 Map이 쥔 동작을 route-mocked로 잠근다.
 *
 * 2026-12-18 공용화 2단계(PR #1685)에서 옛 Map 전용 화면(실행 타임라인·상세 패널·스케줄 패널·요청 dialog)이
 * 공용 화면으로 바뀌며 옛 spec 75건을 지웠다. 이 파일은 그중 **아직 있는 동작**을 공용 화면 기준으로 다시 쓴
 * 것이다. 공용 부품 내부 규칙(확인 대화 tier·사유 길이·멱등 키 수명·결과 5종 문구)은 common UI 시험이
 * 정본이고, 여기서는 Map 배선 — 경로·query·URL deep link·선택·권한 필터·Map 고유 상태 스트립·큐 sensor
 * 게이트·전역 이벤트 필터 — 을 본다. 옛 시험별 대응·제외 근거는 `docs/architecture/common-admin-ui-adoption.md`
 * "mocked e2e 범위 회복" 절.
 */

const PIPELINE = "/ops/pipeline";
const executionUrl = (kind: string, id: string) => `${PIPELINE}?execution=${encodeURIComponent(`${kind}:${id}`)}`;
const row = (page: Page, kind: string, id: string) => page.locator(`[data-work-item-key="${kind}:${id}"]`);
/** 행 선택 — 대상 칸(링크·동작)은 클릭을 행으로 올리지 않으므로 종류 칸을 누른다. */
const selectRow = (page: Page, kind: string, id: string) =>
  row(page, kind, id).getByText(kind === "import_job" ? "적재 작업" : "갱신 요청", { exact: true }).click();
const workList = (page: Page) => page.locator('[data-slot="work-item-list"]');
const detail = (page: Page) => page.getByTestId("pipeline-work-item-detail");
const filters = (page: Page) => page.getByRole("group", { name: "실행 필터" });
const strip = (page: Page) => page.getByRole("region", { name: "파이프라인 상태 스트립" });
const confirmButton = (page: Page) => page.getByRole("alertdialog").locator('button[data-slot="alert-dialog-action"]');

const CREATE_PARAMS = [
  {
    name: "scope_type", label: "범위 유형", kind: "select", required: true,
    options: [
      { value: "provider_dataset", label: "데이터셋" },
      { value: "feature", label: "feature" },
    ],
  },
  {
    name: "provider_dataset_id", label: "provider dataset ID", kind: "integer", required: true, min: 1,
    when: { scope_type: ["provider_dataset"] },
  },
  {
    name: "feature_id", label: "feature ID", kind: "text", required: true,
    when: { scope_type: ["feature"] },
  },
  { name: "priority", label: "우선순위", kind: "integer", required: false, min: 0, max: 100 },
];

function createActions(extra: Record<string, unknown> = {}) {
  const target = { kind: "work_item", id: "update_request" };
  return ok({
    items: [
      { action: "request.create", tier: 1, dry_run: false, target, params: CREATE_PARAMS, ...extra },
      { action: "request.create", tier: 1, dry_run: true, target, params: CREATE_PARAMS },
    ],
  });
}

/** Map 전역 이벤트(`/v1/ops/pipeline/events`) 한 건 — 공용 작업 이벤트와 다른 Map 고유 계약. */
function jobEvent(index: number, overrides: Record<string, unknown> = {}) {
  return {
    event_id: `80000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
    job_id: `90000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
    import_job_dataset_id: null,
    provider_dataset_id: 101,
    sync_scope: "target_grids",
    operation_key: "krex_refresh",
    feature_id: null,
    stage: "loading",
    level: "info",
    code: "provider.page",
    message: `전역 이벤트 ${index}`,
    payload: {},
    occurred_at: `2026-12-17T02:${String(59 - index).padStart(2, "0")}:00.000Z`,
    ...overrides,
  };
}

function eventsPage(items: unknown[], nextCursor: string | null = null) {
  return ok({ canonical_url: "/v1/ops/pipeline/events", items }, { page: { page_size: 50, next_cursor: nextCursor, total: null } });
}

async function openPipeline(page: Page, url = PIPELINE, overrides: Partial<OpsMockState> = {}) {
  const state = await installOpsMock(page, overrides);
  await page.goto(url);
  return state;
}

test.describe("/ops/pipeline 상태 스트립·큐 sensor 게이트", () => {
  test("상태 스트립 KPI와 공용 작업 목록을 함께 그린다", async ({ page }) => {
    await openPipeline(page);
    await expect(page.getByRole("heading", { level: 1, name: /파이프라인/ })).toBeVisible();
    const labels = strip(page).locator("dt");
    for (const label of ["활성 작업", "실행 대기", "최근 24시간 실패"]) {
      await expect(labels.filter({ hasText: label })).toBeVisible();
    }
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await expect(row(page, "update_request", REQUEST_ID)).toContainText("고속도로 돌발");
  });

  test("빈 상태 버킷은 미지값이 아니라 0으로 표시한다", async ({ page }) => {
    await openPipeline(page, PIPELINE, { overview: () => ok(overview({ operationsByStatus: { done: 6, failed: 2 } })) });
    for (const label of ["실행 대기"]) {
      const item = strip(page).locator("dt").filter({ hasText: label }).locator("..");
      await expect(item.getByText("0", { exact: true })).toHaveCount(1);
      await expect(item.getByText("—", { exact: true })).toHaveCount(0);
      await expect(item.getByText("건", { exact: true })).toHaveCount(1);
    }
  });

  test("큐 sensor 중지 시 destructive alert와 요청 생성 비활성 사유", async ({ page }) => {
    await openPipeline(page, PIPELINE, {
      overview: () => ok(overview({ queueSensorStatus: "STOPPED" })),
      requestActions: () => createActions(),
    });
    const alert = page.getByTestId("queue-sensor-alert");
    await expect(alert).toBeVisible();
    await expect(alert).toContainText("갱신 요청 큐 sensor 중지됨");
    const create = page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" });
    await expect(create).toBeDisabled();
    // 사유는 버튼의 접근 가능한 설명으로 잇는다(공용 disabled_reason 규칙).
    await expect(create).toHaveAccessibleDescription("지금 상태에서는 실행할 수 없습니다.");
  });

  for (const scenario of [
    { name: "상태 없음(unknown)", body: overview({ queueSensorStatus: null }) },
    { name: "응답에서 빠짐(missing)", body: overview({ queueSensorPresent: false }) },
    { name: "Dagster 불가", body: overview({ dagsterStatus: "unavailable" }) },
  ]) {
    test(`큐 sensor ${scenario.name} 응답도 요청 생성을 fail-closed로 막는다`, async ({ page }) => {
      await openPipeline(page, PIPELINE, { overview: () => ok(scenario.body), requestActions: () => createActions() });
      await expect(page.getByTestId("queue-sensor-alert")).toBeVisible();
      await expect(page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" })).toBeDisabled();
    });
  }

  test("큐 sensor RUNNING일 때만 요청 생성을 연다", async ({ page }) => {
    await openPipeline(page, PIPELINE, { requestActions: () => createActions() });
    await expect(page.getByTestId("queue-sensor-alert")).toHaveCount(0);
    await expect(page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" })).toBeEnabled();
  });

  test("overview 조회 실패도 요청 생성을 막고 작업 목록은 유지한다", async ({ page }) => {
    await openPipeline(page, PIPELINE, {
      overview: () => problem(503, "DAGSTER_UNAVAILABLE"),
      requestActions: () => createActions(),
    });
    await expect(strip(page).getByText("상태 스트립을 불러오지 못했습니다")).toBeVisible();
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await expect(page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" })).toBeDisabled();
  });

  test("Dagster overview degrade 중에도 DB 작업 목록은 유지한다", async ({ page }) => {
    await openPipeline(page, PIPELINE, { overview: () => ok(overview({ dagsterStatus: "unavailable" })) });
    await expect(page.getByText("Dagster 연결 불가")).toBeVisible();
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
  });

  test("조회 전용 세션은 요청 생성 버튼을 그리지 않는다", async ({ page }) => {
    await openPipeline(page, PIPELINE, { actions: [], requestActions: () => createActions() });
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await expect(page.getByRole("button", { name: "갱신 요청 생성" })).toHaveCount(0);
  });
});

test.describe("/ops/pipeline 실행 타임라인 필터·URL", () => {
  test("필터는 공용 작업 목록 query로 전달된다", async ({ page }) => {
    const state = await openPipeline(page);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await filters(page).getByLabel("종류").selectOption("update_request");
    await filters(page).getByLabel("상태").selectOption("running");
    await expect(page).toHaveURL(/status=running/);
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/work-items");
        return [query?.get("kind"), query?.get("status"), query?.get("page_size")].join("|");
      })
      .toBe("update_request|running|50");
  });

  test("dataset 딥링크는 exact tuple 조건 칩으로 보이고 칩 제거는 세 축을 함께 지운다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?provider_dataset_id=101&sync_scope=target_grids&operation_key=krex_refresh`);
    const chips = page.getByRole("list", { name: "걸린 조건" });
    await expect(chips).toContainText("데이터셋 #101 · target_grids · krex_refresh");
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/work-items");
        return [query?.get("provider_dataset_id"), query?.get("sync_scope"), query?.get("operation_key")].join("|");
      })
      .toBe("101|target_grids|krex_refresh");
    await chips.getByRole("button", { name: /조건 빼기$/ }).click();
    await expect(page).not.toHaveURL(/provider_dataset_id=|sync_scope=|operation_key=/);
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/work-items");
        return [query?.has("provider_dataset_id"), query?.has("sync_scope"), query?.has("operation_key")].join("|");
      })
      .toBe("false|false|false");
  });

  test("provider dataset ID 없는 scope·operation 딥링크는 버리고 조회하지 않는다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?sync_scope=target_grids&operation_key=krex_refresh`);
    await expect(page).not.toHaveURL(/sync_scope=|operation_key=/);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    for (const query of state.queries.get("/v1/ops/work-items") ?? []) {
      expect(query.has("sync_scope")).toBe(false);
      expect(query.has("operation_key")).toBe(false);
    }
  });

  test("옛 자연키(provider·dataset) 딥링크 조건은 조회에 싣지 않는다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?provider=kor-travel-transport&dataset=transport_highway_incidents`);
    await expect(page).not.toHaveURL(/provider=|dataset=/);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    for (const query of state.queries.get("/v1/ops/work-items") ?? []) {
      expect(query.has("provider")).toBe(false);
      expect(query.has("dataset")).toBe(false);
    }
  });

  test("적재 묶음·부모 작업 딥링크는 조건 칩과 query로 이어진다", async ({ page }) => {
    const batch = "55555555-5555-4555-8555-555555555555";
    const state = await openPipeline(page, `${PIPELINE}?load_batch_id=${batch}&parent_job_id=${IMPORT_JOB_ID}`);
    const chips = page.getByRole("list", { name: "걸린 조건" });
    await expect(chips).toContainText(`적재 묶음 ${batch.slice(0, 8)}`);
    await expect(chips).toContainText(`부모 작업 ${IMPORT_JOB_ID.slice(0, 8)}`);
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/work-items");
        return [query?.get("load_batch_id"), query?.get("parent_job_id")].join("|");
      })
      .toBe(`${batch}|${IMPORT_JOB_ID}`);
  });

  test("필터·탭 URL을 초기 복원하고 back/forward로 조사 상태를 재현한다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?kind=update_request&status=running&created_from=2026-12-01T00%3A00%3A00%2B09%3A00&tab=executions`);
    await expect(filters(page).getByLabel("종류")).toHaveValue("update_request");
    await expect(filters(page).getByLabel("상태")).toHaveValue("running");
    await expect(filters(page).getByLabel("생성 시작(ISO)")).toHaveValue("2026-12-01T00:00:00+09:00");

    await filters(page).getByLabel("상태").selectOption("failed");
    await expect(page).toHaveURL(/status=failed/);
    await page.getByRole("tab", { name: "전역 이벤트" }).click();
    await expect(page).toHaveURL(/tab=events/);

    await page.goBack();
    await expect(page.getByRole("tab", { name: "실행 타임라인" })).toHaveAttribute("aria-selected", "true");
    await expect(filters(page).getByLabel("상태")).toHaveValue("failed");
    await page.goBack();
    await expect(filters(page).getByLabel("상태")).toHaveValue("running");
    await page.goForward();
    await expect(filters(page).getByLabel("상태")).toHaveValue("failed");
  });

  test("모르는 종류·상태 딥링크는 화면을 깨뜨리지 않고 조회에서 뺀다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?kind=bogus&status=exploded`);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await expect(filters(page).getByLabel("상태")).toHaveValue("");
    const query = lastQuery(state, "/v1/ops/work-items");
    expect(query?.has("kind")).toBe(false);
    expect(query?.has("status")).toBe(false);
  });

  test("다음 쪽은 서버 cursor를 그대로 보내고 쪽 표시를 바꾼다", async ({ page }) => {
    const state = await openPipeline(page, PIPELINE, {
      workItems: (query) =>
        query.get("cursor") === "cursor-page-2"
          ? pageOf([workItem({ item_id: OTHER_REQUEST_ID, created_at: "2026-12-16T00:00:00.000Z" })])
          : pageOf([workItem()], "cursor-page-2"),
    });
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await workList(page).getByRole("button", { name: "다음" }).click();
    await expect(row(page, "update_request", OTHER_REQUEST_ID)).toBeVisible();
    await expect(workList(page).locator('[data-slot="work-item-page"]')).toHaveText("2쪽 · 이 쪽 1행");
    expect(state.queries.get("/v1/ops/work-items")?.some((query) => query.get("cursor") === "cursor-page-2")).toBe(true);
  });

  test("뒤 쪽을 보는 동안 새 작업 수를 알리고 처음으로 돌아간다", async ({ page }) => {
    const newer = Array.from({ length: 3 }, (_, index) =>
      workItem({ item_id: `66666666-6666-4666-8666-00000000000${index}`, created_at: "2026-12-17T02:59:00.000Z" }));
    let newerReady = false;
    await openPipeline(page, PIPELINE, {
      workItems: (query) => {
        if (query.get("cursor") === "cursor-page-2") {
          return pageOf([workItem({ item_id: OTHER_REQUEST_ID, created_at: "2026-12-16T00:00:00.000Z" })]);
        }
        // 첫 쪽 재조회(새 작업 세기)는 page_size 50으로 온다.
        // 기준은 첫 쪽을 떠날 때의 맨 위 행(REQUEST_ID)이다 — 그 앞의 3건만 새 작업이다.
        if (query.get("page_size") === "50" && !query.has("cursor") && newerReady) return pageOf([...newer, workItem()], "cursor-page-2");
        return pageOf([workItem()], "cursor-page-2");
      },
    });
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    newerReady = true;
    await workList(page).getByRole("button", { name: "다음" }).click();
    const jump = workList(page).getByRole("button", { name: /^새 작업 3건 — 처음으로$/ });
    await expect(jump).toBeVisible();
    // 조사 중인 뒤 쪽은 재정렬하지 않는다 — 새 작업 행이 끼어들지 않는다.
    await expect(row(page, "update_request", "66666666-6666-4666-8666-000000000000")).toHaveCount(0);
    await jump.click();
    await expect(workList(page).locator('[data-slot="work-item-page"]')).toHaveText(/^1쪽/);
  });

  test("뒤 쪽을 보는 동안 새 작업이 없으면 새 작업 안내를 띄우지 않는다", async ({ page }) => {
    const state = await openPipeline(page, PIPELINE, {
      workItems: (query) =>
        query.get("cursor") === "cursor-page-2"
          ? pageOf([workItem({ item_id: OTHER_REQUEST_ID, created_at: "2026-12-16T00:00:00.000Z" })])
          : pageOf([workItem()], "cursor-page-2"),
    });
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await workList(page).getByRole("button", { name: "다음" }).click();
    await expect(row(page, "update_request", OTHER_REQUEST_ID)).toBeVisible();
    // 첫 쪽 재조회(새 작업 세기) 응답이 그려질 시간을 준 뒤에도 안내가 없어야 한다. 같은 흐름에서 새 작업이 있으면
    // 안내가 뜬다는 것은 바로 위 시험이 본다 — 여기서는 기다린 뒤 0건을 확인한다.
    await expect.poll(() => (state.queries.get("/v1/ops/work-items") ?? []).filter((q) => !q.has("cursor")).length).toBeGreaterThan(1);
    await page.waitForLoadState("networkidle");
    await expect(workList(page).locator('[data-slot="work-item-newer"]')).toHaveCount(0);
  });

  test("생성 시각 입력 중의 미완성 값은 조회에 싣지 않고 history도 쌓지 않는다", async ({ page }) => {
    const state = await openPipeline(page);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    const historyLength = await page.evaluate(() => window.history.length);
    await filters(page).getByLabel("생성 시작(ISO)").pressSequentially("2026-12-0");
    await expect(page).toHaveURL(/created_from=2026-12-0/);
    expect(await page.evaluate(() => window.history.length)).toBe(historyLength);
    for (const query of state.queries.get("/v1/ops/work-items") ?? []) expect(query.has("created_from")).toBe(false);
    await filters(page).getByLabel("생성 시작(ISO)").pressSequentially("1T00:00:00+09:00");
    await expect.poll(() => lastQuery(state, "/v1/ops/work-items")?.get("created_from")).toBe("2026-12-01T00:00:00+09:00");
  });

  test("필터를 바꾸면 이전 cursor를 버리고 첫 쪽부터 조회한다", async ({ page }) => {
    const state = await openPipeline(page, PIPELINE, {
      workItems: (query) => (query.get("cursor") ? pageOf([workItem({ item_id: OTHER_REQUEST_ID })]) : pageOf([workItem()], "cursor-page-2")),
    });
    await workList(page).getByRole("button", { name: "다음" }).click();
    await expect(row(page, "update_request", OTHER_REQUEST_ID)).toBeVisible();
    await filters(page).getByLabel("상태").selectOption("failed");
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/work-items");
        return `${query?.get("status")}|${query?.has("cursor")}`;
      })
      .toBe("failed|false");
    await expect(workList(page).locator('[data-slot="work-item-page"]')).toHaveText(/^1쪽/);
  });

  test("작업 목록 조회 실패는 오류와 다시 시도를 보인다", async ({ page }) => {
    let fail = true;
    await openPipeline(page, PIPELINE, {
      workItems: () => (fail ? problem(500, "INTERNAL") : pageOf([workItem()])),
    });
    const error = workList(page).getByRole("alert");
    await expect(error).toContainText("실행 목록을 불러오지 못했습니다.");
    fail = false;
    await error.getByRole("button", { name: "다시 시도" }).click();
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
  });
});

test.describe("/ops/pipeline 작업 상세", () => {
  test("행 클릭은 URL에 실행을 남기고 상세(요약·구성원·연결·이벤트)를 연다", async ({ page }) => {
    const state = await openPipeline(page, PIPELINE, {
      workItemDetail: (kind, id) =>
        ok(workItemDetail(workItem({ kind, item_id: id, run: { run_id: RUN_ID, status: "STARTED" } }), {
          members: [{ key: "101|target_grids|krex_refresh", label: "고속도로 돌발 · target_grids", status: "running", run_id: RUN_ID }],
          related: [{ relation: "projected", kind: "import_job", id: IMPORT_JOB_ID, label: "대표 적재 작업" }],
        })),
      workItemEvents: () => pageOf([opsEvent(1, { message: "krex page 3/9" })], null, 50),
    });
    await selectRow(page, "update_request", REQUEST_ID);
    await expect(page).toHaveURL(new RegExp(`execution=update_request%3A${REQUEST_ID}`));
    const panel = detail(page);
    await expect(panel.locator('[data-slot="work-item-detail"]')).toBeVisible();
    await expect(panel.locator('[data-slot="work-item-summary"]')).toContainText(REQUEST_ID);
    await expect(panel.locator('[data-slot="work-item-members"]')).toContainText("고속도로 돌발 · target_grids");
    const related = panel.locator('[data-slot="work-item-related"]');
    await expect(related.getByRole("link", { name: /대표 적재 작업/ })).toHaveAttribute(
      "href",
      executionUrl("import_job", IMPORT_JOB_ID),
    );
    await expect(panel.locator('[data-slot="work-item-events"]')).toContainText("krex page 3/9");
    expect(queryCount(state, `/v1/ops/work-items/update_request/${REQUEST_ID}/events`)).toBeGreaterThan(0);
  });

  test("요청 실패 원인과 오류 이벤트를 상세에 보인다", async ({ page }) => {
    await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      workItemDetail: (kind, id) =>
        ok(workItemDetail(workItem({
          kind, item_id: id, status: "failed", allowed_actions: [],
          error: { code: "PROVIDER_TIMEOUT", message: "krex fetch timeout — 10분 뒤 재발행" },
        }))),
      workItemEvents: () => pageOf([opsEvent(2, { level: "ERROR", event: "request.failed", message: "krex fetch timeout" })], null, 50),
    });
    const panel = detail(page);
    await expect(panel.locator('[data-slot="work-item-error"]')).toContainText("krex fetch timeout — 10분 뒤 재발행");
    await expect(panel.locator('[data-slot="work-item-events"]')).toContainText("request.failed");
  });

  test("이벤트 최소 수준을 고르면 같은 작업의 이벤트를 다시 조회한다", async ({ page }) => {
    const state = await openPipeline(page, executionUrl("update_request", REQUEST_ID));
    await expect(detail(page).locator('[data-slot="work-item-detail"]')).toBeVisible();
    await detail(page).getByLabel("최소 수준").selectOption("WARNING");
    await expect
      .poll(() => lastQuery(state, `/v1/ops/work-items/update_request/${REQUEST_ID}/events`)?.get("min_level"))
      .toBe("WARNING");
  });

  test("상세 닫기는 URL에서 실행을 지우고 원래 행으로 초점을 돌린다", async ({ page }) => {
    await openPipeline(page);
    await selectRow(page, "update_request", REQUEST_ID);
    await expect(detail(page)).toBeVisible();
    await detail(page).getByRole("button", { name: "닫기" }).click();
    await expect(page).not.toHaveURL(/execution=/);
    await expect(detail(page)).toHaveCount(0);
    await expect(row(page, "update_request", REQUEST_ID)).toBeFocused();
  });

  test("상세 열기·닫기는 browser history로 복원된다", async ({ page }) => {
    await openPipeline(page);
    await selectRow(page, "update_request", REQUEST_ID);
    await expect(detail(page)).toBeVisible();
    await page.goBack();
    await expect(detail(page)).toHaveCount(0);
    await page.goForward();
    await expect(detail(page)).toBeVisible();
  });

  test("programmatic history 변경도 상세와 탭에 반영된다", async ({ page }) => {
    await openPipeline(page);
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await page.evaluate((url) => window.history.pushState(null, "", url), executionUrl("update_request", REQUEST_ID));
    await expect(detail(page)).toBeVisible();
    await page.evaluate(() => window.history.pushState(null, "", "/ops/pipeline?tab=schedules"));
    await expect(page.getByRole("tab", { name: "스케줄" })).toHaveAttribute("aria-selected", "true");
  });

  test("A→B 상세 전환은 앞 작업의 동작 결과를 B로 옮기지 않는다", async ({ page }) => {
    await openPipeline(page, PIPELINE, {
      workItems: () => pageOf([workItem(), workItem({ item_id: OTHER_REQUEST_ID })]),
      runAction: (post) => outcome(post, "blocked", { reason_code: "ACTION_BLOCKED" }),
    });
    await selectRow(page, "update_request", REQUEST_ID);
    await detail(page).locator('[data-slot="work-item-actions"]').getByRole("button", { name: "지금 실행" }).click();
    await confirmButton(page).click();
    const status = detail(page).locator('[data-slot="ops-action-status"]');
    await expect(status).toContainText("지금 상태에서는 실행할 수 없습니다.");
    await selectRow(page, "update_request", OTHER_REQUEST_ID);
    await expect(page).toHaveURL(new RegExp(`execution=update_request%3A${OTHER_REQUEST_ID}`));
    await expect(detail(page).locator('[data-slot="work-item-summary"]')).toContainText(OTHER_REQUEST_ID);
    await expect(detail(page).locator('[data-slot="ops-action-status"]')).toHaveCount(0);
  });

  test("서버가 막은 취소·지금 실행은 사유와 함께 비활성으로 보인다", async ({ page }) => {
    await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      workItemDetail: (kind, id) =>
        ok(workItemDetail(workItem({
          kind, item_id: id, status: "canceling",
          cancellation: { state: "in_progress", reason: "운영자 취소", retryable: false, unresolved: 2, warnings: ["run 1건 응답 없음"] },
          allowed_actions: [
            { action: "request.cancel", tier: 2, dry_run: false, disabled_reason: "IDEMPOTENCY_IN_PROGRESS" },
            { action: "request.dispatch", tier: 1, dry_run: false, disabled_reason: "ACTION_BLOCKED" },
          ],
        }))),
    });
    const actions = detail(page).locator('[data-slot="work-item-actions"]');
    await expect(actions.getByRole("button", { name: "작업 취소" })).toBeDisabled();
    await expect(actions.getByRole("button", { name: "지금 실행" })).toBeDisabled();
    await expect(actions).toContainText("같은 요청을 처리하고 있습니다.");
    const cancellation = detail(page).locator('[data-slot="work-item-cancellation-section"]');
    await expect(cancellation).toContainText("취소 진행 중");
    await expect(cancellation).toContainText("불가");
    await expect(cancellation).toContainText("run 1건 응답 없음");
  });

  test("지금 실행의 '변경 없음'(이미 실행 중) 결과를 그대로 알린다", async ({ page }) => {
    const state = await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      workItemDetail: (kind, id) => ok(workItemDetail(workItem({ kind, item_id: id, status: "running" }))),
      runAction: (post) => outcome(post, "unchanged"),
    });
    await detail(page).locator('[data-slot="work-item-actions"]').getByRole("button", { name: "지금 실행" }).click();
    await confirmButton(page).click();
    await expect(detail(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "unchanged");
    expect(state.posts).toHaveLength(1);
    expect(state.posts[0]?.body).toMatchObject({ action: "request.dispatch", target: { kind: "update_request", id: REQUEST_ID } });
  });

  test("동작 응답 유실(502)은 같은 멱등 키·본문으로만 다시 보낸다", async ({ page }) => {
    let failures = 1;
    const state = await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      runAction: (post) => (failures-- > 0 ? problem(502, "BAD_GATEWAY") : outcome(post, "accepted")),
    });
    const actions = detail(page).locator('[data-slot="work-item-actions"]');
    await actions.getByRole("button", { name: "지금 실행" }).click();
    await confirmButton(page).click();
    await expect(actions.locator('[data-slot="ops-action-status"]')).toContainText("요청을 보내지 못했습니다.");
    await actions.getByRole("button", { name: "다시 시도" }).click();
    await expect.poll(() => state.posts.length).toBe(2);
    expect(state.posts[1]?.idempotencyKey).toBe(state.posts[0]?.idempotencyKey);
    expect(state.posts[1]?.body).toEqual(state.posts[0]?.body);
  });

  test("결과 미상(unknown)은 새 요청을 만들지 않고 결과 확인으로만 잇는다", async ({ page }) => {
    let checks = 0;
    const state = await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      runAction: (post) => outcome(post, "unknown"),
      checkAction: (actionId) => {
        checks += 1;
        return ok({ action: "request.dispatch", action_id: actionId, target: { kind: "update_request", id: REQUEST_ID }, result: "accepted", reason_code: null, effect: null });
      },
    });
    const actions = detail(page).locator('[data-slot="work-item-actions"]');
    await actions.getByRole("button", { name: "지금 실행" }).click();
    await confirmButton(page).click();
    await expect(actions.locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "unknown");
    await expect(actions.getByRole("button", { name: "지금 실행" })).toBeDisabled();
    await actions.getByRole("button", { name: "결과 확인", exact: true }).click();
    await expect(actions.locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "accepted");
    expect(checks).toBe(1);
    expect(state.posts).toHaveLength(1);
  });

  test("상세 동작 이력은 이 작업 대상으로 조회한다", async ({ page }) => {
    const state = await openPipeline(page, executionUrl("update_request", REQUEST_ID));
    await expect(detail(page).getByRole("region", { name: "운영 동작 이력" })).toBeVisible();
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/actions");
        return `${query?.get("target_kind")}|${query?.get("target_id")}`;
      })
      .toBe(`update_request|${REQUEST_ID}`);
  });

  test("상세 조회 실패는 오류와 다시 시도를 보인다", async ({ page }) => {
    let fail = true;
    await openPipeline(page, executionUrl("update_request", REQUEST_ID), {
      workItemDetail: (kind, id) => (fail ? problem(500, "INTERNAL") : ok(workItemDetail(workItem({ kind, item_id: id })))),
    });
    const error = detail(page).getByRole("alert");
    await expect(error).toContainText("실행 상세를 불러오지 못했습니다.");
    fail = false;
    await error.getByRole("button", { name: "다시 시도" }).click();
    await expect(detail(page).locator('[data-slot="work-item-summary"]')).toBeVisible();
  });
});

test.describe("/ops/pipeline 갱신 요청 생성", () => {
  async function openCreate(page: Page, overrides: Partial<OpsMockState> = {}) {
    const state = await openPipeline(page, PIPELINE, { requestActions: () => createActions(), ...overrides });
    await page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" }).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toBeVisible();
    return { state, dialog };
  }

  test("범위 유형에 따라 입력 칸을 바꾸고 생성 요청은 서버 명세 params로 보낸다", async ({ page }) => {
    const { state, dialog } = await openCreate(page, {
      runAction: (post) => outcome(post, "accepted", { effect: { work_item: { kind: "update_request", item_id: OTHER_REQUEST_ID } } }),
    });
    await dialog.getByLabel("범위 유형").selectOption("feature");
    await expect(dialog.getByLabel("feature ID")).toBeVisible();
    await expect(dialog.getByLabel("provider dataset ID")).toHaveCount(0);
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await dialog.getByLabel("우선순위").fill("70");
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toEqual({
      action: "request.create",
      target: { kind: "work_item", id: "update_request" },
      params: { scope_type: "provider_dataset", provider_dataset_id: 101, priority: 70 },
    });
    // 생성된 작업으로 상세를 연다.
    await expect(page).toHaveURL(new RegExp(`execution=update_request%3A${OTHER_REQUEST_ID}`));
  });

  test("미리보기는 같은 입력으로 dry-run을 보내고 입력이 바뀌면 앞 계획을 숨긴다", async ({ page }) => {
    const { state, dialog } = await openCreate(page, {
      runAction: (post) =>
        post.body.dry_run
          ? outcome(post, "accepted", {
              effect: { plan: { dataset_memberships: [{ provider_dataset_id: 101, sync_scope: "target_grids", operation_key: "krex_refresh" }] } },
            })
          : outcome(post, "accepted"),
    });
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await dialog.getByRole("button", { name: "미리보기(dry-run)" }).click();
    await expect(dialog.locator('[data-slot="request-dry-run-plan"]')).toContainText("영향 membership 1건");
    expect(state.posts[0]?.body).toMatchObject({ action: "request.create", dry_run: true, params: { provider_dataset_id: 101 } });
    await dialog.getByLabel("provider dataset ID").fill("102");
    await expect(dialog.locator('[data-slot="request-dry-run-plan"]')).toHaveCount(0);
    await expect(dialog.getByText("입력이 바뀌어 앞 미리보기를 숨겼습니다.")).toBeVisible();
  });

  test("닫고 다시 열면 입력과 미리보기가 남지 않는다", async ({ page }) => {
    const { dialog } = await openCreate(page, {
      runAction: (post) => outcome(post, "accepted", { effect: { plan: { dataset_memberships: [] } } }),
    });
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await dialog.getByRole("button", { name: "미리보기(dry-run)" }).click();
    await expect(dialog.locator('[data-slot="request-dry-run-plan"]')).toBeVisible();
    await dialog.getByRole("button", { name: "닫기" }).click();
    await page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" }).click();
    const reopened = page.getByRole("alertdialog");
    await expect(reopened.getByLabel("범위 유형")).toHaveValue("");
    await expect(reopened.locator('[data-slot="request-dry-run-plan"]')).toHaveCount(0);
  });

  test("우선순위 소수·범위 밖 값은 보내지 않고 입력 오류로 막는다", async ({ page }) => {
    const { state, dialog } = await openCreate(page);
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await dialog.getByLabel("우선순위").fill("1.5");
    await expect(dialog.getByText("정수를 입력하세요.")).toBeVisible();
    await expect(confirmButton(page)).toBeDisabled();
    await dialog.getByLabel("우선순위").fill("101");
    await expect(confirmButton(page)).toBeDisabled();
    await dialog.getByLabel("우선순위").fill("");
    await expect(confirmButton(page)).toBeEnabled();
    expect(state.posts).toHaveLength(0);
  });

  test("필수 입력이 비면 제출을 막는다", async ({ page }) => {
    const { state, dialog } = await openCreate(page);
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await expect(confirmButton(page)).toBeDisabled();
    await dialog.getByLabel("provider dataset ID").fill("0");
    await expect(confirmButton(page)).toBeDisabled();
    expect(state.posts).toHaveLength(0);
  });

  test("요청 명세 조회 실패는 생성 버튼을 그리지 않는다(fail-closed)", async ({ page }) => {
    await openPipeline(page, PIPELINE, { requestActions: () => problem(503, "CATALOG_UNAVAILABLE") });
    await expect(row(page, "update_request", REQUEST_ID)).toBeVisible();
    await expect(page.getByRole("button", { name: "갱신 요청 생성" })).toHaveCount(0);
  });

  test("서버가 막은 요청 생성(precheck 실패 등)은 이유와 함께 비활성", async ({ page }) => {
    await openPipeline(page, PIPELINE, { requestActions: () => createActions({ disabled_reason: "RECOVERY_NEEDS_OPERATOR" }) });
    const create = page.getByTestId("pipeline-request-create").getByRole("button", { name: "갱신 요청 생성" });
    await expect(create).toBeDisabled();
    await expect(page.getByTestId("pipeline-request-create")).toContainText("자동 복구가 안전하지 않아 운영자 확인이 필요합니다.");
  });

  test("제출 시점의 막힘(blocked)은 이유 코드를 문구로 보인다", async ({ page }) => {
    const { dialog } = await openCreate(page, {
      runAction: (post) => outcome(post, "blocked", { reason_code: "COOLDOWN" }),
    });
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await confirmButton(page).click();
    const create = page.getByTestId("pipeline-request-create");
    await expect(create.locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "blocked");
    await expect(create).toContainText("대기 시간이 끝나지 않았습니다.");
  });

  test("같은 범위의 활성 요청 재사용(unchanged)도 그 요청을 연다", async ({ page }) => {
    const { dialog } = await openCreate(page, {
      runAction: (post) => outcome(post, "unchanged", { effect: { work_item: { kind: "update_request", item_id: REQUEST_ID } } }),
    });
    await dialog.getByLabel("범위 유형").selectOption("provider_dataset");
    await dialog.getByLabel("provider dataset ID").fill("101");
    await confirmButton(page).click();
    const create = page.getByTestId("pipeline-request-create");
    await expect(create.locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "unchanged");
    await expect(create.getByRole("link", { name: "타임라인에서 보기" })).toHaveAttribute("href", executionUrl("update_request", REQUEST_ID));
    await expect(page).toHaveURL(new RegExp(`execution=update_request%3A${REQUEST_ID}`));
  });
});

test.describe("/ops/pipeline 스케줄", () => {
  const scheduleRow = (page: Page, name = SCHEDULE_NAME) => page.locator(`[data-schedule-key="schedule:${name}"]`);

  test("스케줄 행을 고르면 URL에 남기고 그 대상의 동작 이력을 연다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`);
    // 이름 칸은 링크라 주기 칸을 눌러 행을 고른다.
    await scheduleRow(page).locator('[data-slot="schedule-board-cron"]').click();
    await expect(page).toHaveURL(new RegExp(`schedule=${SCHEDULE_NAME}`));
    await expect(page.getByTestId("schedule-action-history")).toContainText(SCHEDULE_NAME);
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/actions");
        return `${query?.get("target_kind")}|${query?.get("target_id")}`;
      })
      .toBe(`schedule|${SCHEDULE_NAME}`);
  });

  test("?schedule= 딥링크는 스케줄 탭을 열고 그 행을 강조한다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?schedule=${SCHEDULE_NAME}`);
    await expect(page.getByRole("tab", { name: "스케줄" })).toHaveAttribute("aria-selected", "true");
    await expect(scheduleRow(page)).toHaveAttribute("aria-current", "true");
    await expect(page.getByRole("heading", { level: 1, name: /스케줄·센서/ })).toBeVisible();
  });

  test("센서 딥링크(sensor:)는 센서 대상 이력을 연다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules&schedule=sensor:${QUEUE_SENSOR}`, {
      schedules: () => ok({
        items: [scheduleItem(), scheduleItem({ name: QUEUE_SENSOR, kind: "sensor", cron: null, default_cron: null, allowed_actions: [] })],
      }),
    });
    await expect(page.locator(`[data-schedule-key="sensor:${QUEUE_SENSOR}"]`)).toHaveAttribute("aria-current", "true");
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/actions");
        return `${query?.get("target_kind")}|${query?.get("target_id")}`;
      })
      .toBe(`sensor|${QUEUE_SENSOR}`);
  });

  test("즉시 실행이 막힌 스케줄은 사유와 함께 비활성", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?tab=schedules`, {
      schedules: () => ok({
        items: [scheduleItem({
          allowed_actions: [{ action: "job.launch", tier: 1, dry_run: false, disabled_reason: "ALREADY_RUNNING" }],
        })],
      }),
    });
    const launch = scheduleRow(page).getByRole("button", { name: "실행 시작" });
    await expect(launch).toBeDisabled();
    await expect(launch).toHaveAccessibleDescription("이미 실행 중입니다.");
  });

  test("스케줄 즉시 실행은 job.launch 하나를 보낸다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`);
    await scheduleRow(page).getByRole("button", { name: "실행 시작" }).click();
    await expect(page.getByRole("alertdialog")).toContainText("이 스케줄의 job을 지금 한 번 실행합니다.");
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toMatchObject({ action: "job.launch", target: { kind: "schedule", id: SCHEDULE_NAME } });
  });

  test("cron 변경은 지연 반영 안내와 지금 cron을 초깃값으로 보이고, 형식이 틀리면 막는다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`);
    await scheduleRow(page).getByRole("button", { name: "cron 변경" }).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("바로 적용되지 않을 수 있습니다");
    await expect(dialog.getByLabel("cron 식")).toHaveValue("0 * * * *");
    await dialog.getByLabel("cron 식").fill("not a cron");
    await dialog.getByLabel(/사유/).fill("e2e cron 형식 검사");
    await expect(confirmButton(page)).toBeDisabled();
    await dialog.getByLabel("cron 식").fill("15 * * * *");
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toMatchObject({
      action: "schedule.set_cron",
      params: { cron: "15 * * * *" },
      reason: "e2e cron 형식 검사",
    });
  });

  test("cron override 해제는 schedule.clear_cron으로 보내고 override 상태를 보인다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`, {
      schedules: () => ok({
        items: [scheduleItem({
          cron: "15 * * * *", override_cron: "15 * * * *", override_effective: false, flags: { override: true, overdue: false },
          allowed_actions: [{ action: "schedule.clear_cron", tier: 2, dry_run: false }],
        })],
      }),
    });
    await expect(scheduleRow(page).locator('[data-slot="schedule-board-override-mismatch"]')).toBeVisible();
    await scheduleRow(page).getByRole("button", { name: "cron 기본값으로 되돌리기" }).click();
    await page.getByRole("alertdialog").getByLabel(/사유/).fill("기본 cron 복귀");
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toMatchObject({ action: "schedule.clear_cron", target: { kind: "schedule", id: SCHEDULE_NAME } });
  });

  test("스케줄 명령 502는 호출 실패로 알리고 같은 키로만 다시 보낸다", async ({ page }) => {
    let failures = 1;
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`, {
      runAction: (post: ActionPost) => (failures-- > 0 ? problem(502, "DAGSTER_UNAVAILABLE") : outcome(post, "accepted")),
    });
    await scheduleRow(page).getByRole("button", { name: "스케줄 끄기" }).click();
    await confirmButton(page).click();
    await expect(scheduleRow(page).locator('[data-slot="ops-action-status"]')).toContainText("요청을 보내지 못했습니다.");
    await expect(scheduleRow(page).getByRole("button", { name: "스케줄 끄기" })).toBeDisabled();
    await scheduleRow(page).getByRole("button", { name: "다시 시도" }).click();
    await expect.poll(() => state.posts.length).toBe(2);
    expect(state.posts[1]?.idempotencyKey).toBe(state.posts[0]?.idempotencyKey);
  });

  test("확정 거부(rejected) 뒤 같은 명령은 새 멱등 키로 보낸다", async ({ page }) => {
    let rejectFirst = true;
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`, {
      runAction: (post) => {
        if (rejectFirst) {
          rejectFirst = false;
          return outcome(post, "rejected", { reason_code: "DAGSTER_REJECTED" });
        }
        return outcome(post, "accepted");
      },
    });
    await scheduleRow(page).getByRole("button", { name: "스케줄 끄기" }).click();
    await confirmButton(page).click();
    await expect(scheduleRow(page)).toContainText("Dagster가 요청을 거절했습니다.");
    await scheduleRow(page).getByRole("button", { name: "스케줄 끄기" }).click();
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(2);
    expect(state.posts[1]?.idempotencyKey).not.toBe(state.posts[0]?.idempotencyKey);
  });

  test("접수(accepted) 뒤 같은 스냅샷 동안은 같은 명령을 다시 보내지 않는다(반영 대기)", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules`);
    await scheduleRow(page).getByRole("button", { name: "스케줄 끄기" }).click();
    await confirmButton(page).click();
    await expect(scheduleRow(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "accepted");
    await expect(scheduleRow(page).locator('[data-slot="ops-action-awaiting-refresh"]')).toBeVisible();
    await expect(scheduleRow(page).getByRole("button", { name: "스케줄 끄기" })).toBeDisabled();
    expect(state.posts).toHaveLength(1);
  });

  test("결과 미상 명령은 이력에서 운영자 확정으로 닫는다", async ({ page }) => {
    const actionId = "77777777-7777-4777-8777-777777777777";
    const state = await openPipeline(page, `${PIPELINE}?tab=schedules&schedule=${SCHEDULE_NAME}`, {
      history: () => pageOf([{
        action: "schedule.stop", action_id: actionId, actor: "admin", attempt: 1,
        created_at: GENERATED, updated_at: GENERATED, result: "unknown", state: "done", tier: 1,
        target: { kind: "schedule", id: SCHEDULE_NAME }, reason: null, reason_code: null, resolved_by: null,
      }], null, 20),
    });
    const history = page.getByTestId("schedule-action-history");
    await history.getByRole("button", { name: "결과 확인 처리" }).click();
    const dialog = page.getByRole("alertdialog");
    await dialog.getByLabel("확인 결과").selectOption("applied");
    await dialog.getByLabel(/확인 근거/).fill("Dagster에서 STOPPED 확인");
    await dialog.getByRole("button", { name: "기록하고 확정" }).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.path).toBe(`/v1/ops/actions/${actionId}/resolve`);
    expect(state.posts[0]?.body).toMatchObject({ resolution: "applied", reason: "Dagster에서 STOPPED 확인" });
  });

  test("스케줄 목록 조회 실패는 오류와 다시 시도를 보인다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?tab=schedules`, { schedules: () => problem(503, "DAGSTER_UNAVAILABLE") });
    await expect(page.locator('[data-slot="schedule-board-error"]')).toContainText("스케줄·센서를 불러오지 못했습니다.");
  });
});

test.describe("/ops/pipeline 전역 이벤트", () => {
  const eventField = (page: Page, label: string) => page.getByLabel(label, { exact: true });

  test("dataset 이벤트 딥링크는 exact scope 필터를 복원해 조회한다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=events&provider_dataset_id=101&sync_scope=target_grids`, {
      pipelineEvents: () => eventsPage([jobEvent(1)]),
    });
    await expect(eventField(page, "이벤트 provider dataset ID 필터")).toHaveValue("101");
    await expect(eventField(page, "이벤트 sync scope 필터")).toHaveValue("target_grids");
    await expect
      .poll(() => {
        const query = lastQuery(state, "/v1/ops/pipeline/events");
        return [query?.get("provider_dataset_id"), query?.get("sync_scope")].join("|");
      })
      .toBe("101|target_grids");
    await expect(page.getByText("전역 이벤트 1")).toBeVisible();
  });

  test("provider dataset ID를 바꾸면 scope를 함께 비우고 ID 없이는 scope를 잠근다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?tab=events&provider_dataset_id=101&sync_scope=target_grids`, {
      pipelineEvents: () => eventsPage([jobEvent(1)]),
    });
    await eventField(page, "이벤트 provider dataset ID 필터").fill("102");
    await expect(page).toHaveURL(/provider_dataset_id=102/);
    await expect(page).not.toHaveURL(/sync_scope=/);
    await expect(eventField(page, "이벤트 sync scope 필터")).toHaveValue("");
    await eventField(page, "이벤트 provider dataset ID 필터").fill("");
    await expect(eventField(page, "이벤트 sync scope 필터")).toBeDisabled();
  });

  test("provider dataset ID 입력은 focus와 URL 상태를 유지한다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?tab=events`, { pipelineEvents: () => eventsPage([jobEvent(1)]) });
    const field = eventField(page, "이벤트 provider dataset ID 필터");
    await field.fill("101");
    await expect(field).toBeFocused();
    await expect(field).toHaveValue("101");
    await expect(page).toHaveURL(/provider_dataset_id=101/);
  });

  test("event tuple은 Back/Forward를 따르고 불완전 tuple에서 scope·cursor를 함께 비운다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=events&provider_dataset_id=101&sync_scope=target_grids`, {
      pipelineEvents: (query) => (query.get("cursor") ? eventsPage([jobEvent(2)]) : eventsPage([jobEvent(1)], "event-cursor-page-2")),
    });
    await page.getByRole("button", { name: "job 이벤트 다음 페이지" }).click();
    await expect
      .poll(() => state.queries.get("/v1/ops/pipeline/events")?.some((query) => query.get("cursor") === "event-cursor-page-2"))
      .toBe(true);
    const before = queryCount(state, "/v1/ops/pipeline/events");
    await page.evaluate(() => window.history.pushState(null, "", "/ops/pipeline?tab=events&sync_scope=target_grids"));
    await expect(page).not.toHaveURL(/sync_scope=/);
    await expect(eventField(page, "이벤트 sync scope 필터")).toBeDisabled();
    await expect(page.getByText(/page 1/)).toBeVisible();
    await expect
      .poll(() =>
        (state.queries.get("/v1/ops/pipeline/events") ?? [])
          .slice(before)
          .some((query) => !query.has("provider_dataset_id") && !query.has("sync_scope") && !query.has("cursor")))
      .toBe(true);
    await page.goBack();
    await expect(eventField(page, "이벤트 provider dataset ID 필터")).toHaveValue("101");
    await expect(eventField(page, "이벤트 sync scope 필터")).toHaveValue("target_grids");
    await page.goForward();
    await expect(eventField(page, "이벤트 provider dataset ID 필터")).toHaveValue("");
  });

  test("focus 중 programmatic history 변경은 provider dataset ID와 scope를 함께 교체한다", async ({ page }) => {
    const state = await openPipeline(page, `${PIPELINE}?tab=events&provider_dataset_id=201&sync_scope=alpha-scope`, {
      pipelineEvents: () => eventsPage([jobEvent(1)]),
    });
    await expect(eventField(page, "이벤트 provider dataset ID 필터")).toHaveValue("201");
    const field = eventField(page, "이벤트 sync scope 필터");
    await field.focus();
    const start = queryCount(state, "/v1/ops/pipeline/events");
    await page.evaluate(() =>
      window.history.pushState(null, "", "/ops/pipeline?tab=events&provider_dataset_id=202&sync_scope=beta-scope"));
    await expect(field).toBeFocused();
    await expect(eventField(page, "이벤트 provider dataset ID 필터")).toHaveValue("202");
    await expect(field).toHaveValue("beta-scope");
    await expect
      .poll(() =>
        (state.queries.get("/v1/ops/pipeline/events") ?? [])
          .slice(start)
          .some((query) => query.get("provider_dataset_id") === "202" && query.get("sync_scope") === "beta-scope"))
      .toBe(true);
  });

  test("이벤트 행의 작업 열기는 실행 타임라인 상세로 간다", async ({ page }) => {
    await openPipeline(page, `${PIPELINE}?tab=events`, {
      pipelineEvents: () => eventsPage([jobEvent(1, { job_id: IMPORT_JOB_ID })]),
    });
    await page.getByRole("button", { name: new RegExp(`^작업 ${IMPORT_JOB_ID.slice(0, 8)}.* 상세 열기$`) }).click();
    await expect(page).toHaveURL(new RegExp(`execution=import_job%3A${IMPORT_JOB_ID}`));
    await expect(page.getByRole("tab", { name: "실행 타임라인" })).toHaveAttribute("aria-selected", "true");
  });
});
