import { expect, type Page, test } from "@playwright/test";

import {
  type OpsMockState,
  DATASET_KEY,
  OTHER_DATASET_KEY,
  OTHER_REQUEST_ID,
  REQUEST_ID,
  datasetDetail,
  datasetItem,
  installOpsMock,
  lastQuery,
  ok,
  opsEvent,
  outcome,
  policyDocument,
  problem,
  workItem,
} from "./ops-common-mock";

/**
 * `/ops/datasets` — 공용 데이터셋 신선도 화면(parity §3.3, `DatasetFreshness`·`DatasetDetail`·`PolicyEditor`)
 * 위의 Map 배선을 route-mocked로 잠근다.
 *
 * 2026-12-18 공용화 2단계(PR #1685)에서 옛 Map 전용 그리드·drawer·정책 편집기가 공용 화면으로 바뀌며 옛 spec
 * 49건을 지웠다. 이 파일은 그중 **아직 있는 동작**(그리드·검색·상태 필터·상세 상태/이력·정책 저장·fixture
 * 미리보기·지금 갱신·딥링크 fail-closed·원천 degrade)을 공용 화면 기준으로 다시 쓴 것이다. 동작 버튼의
 * 공용 규칙(확인 대화·멱등 키·결과 문구)은 common UI 시험이 정본이다. 옛 시험별 대응·제외 근거는
 * `docs/architecture/common-admin-ui-adoption.md` "mocked e2e 범위 회복" 절.
 */

const DATASETS = "/ops/datasets";
const datasetUrl = (key: string, panel?: string) =>
  `${DATASETS}?dataset=${encodeURIComponent(key)}${panel ? `&panel=${panel}` : ""}`;
const grid = (page: Page) => page.locator('[data-slot="dataset-freshness"]');
const gridRow = (page: Page, key: string) =>
  page.locator(`[data-slot="dataset-freshness-table"] tr[data-dataset-key="${key}"]`);
/** 행 선택 — 링크·동작 칸은 피해서 provider 차원 칸을 누른다. */
const selectRow = (page: Page, key: string) => gridRow(page, key).locator('[data-dimension="provider"]').click();
const filters = (page: Page) => page.locator('[data-slot="dataset-freshness-filters"]');
const detail = (page: Page) => page.locator('[data-slot="dataset-detail"]');
const confirmButton = (page: Page) => page.getByRole("alertdialog").locator('button[data-slot="alert-dialog-action"]');

const SECOND = datasetItem({
  dataset_key: OTHER_DATASET_KEY,
  label: "도시공원 표준데이터",
  state: "never_run",
  actual: { last_success_at: null, last_attempt_at: null, observed_interval_p50_ms: null },
  issues: { open_count: 2, severity_counts: { high: 2 } },
  dimensions: [
    { key: "provider", label: "provider", value: "data-go-kr" },
    { key: "dataset", label: "dataset", value: "city_parks" },
    { key: "sync_scope", label: "범위", value: "target_grids" },
  ],
});
const FAILING = datasetItem({
  dataset_key: "303|*|dataset_wide",
  label: "휴게소 유가",
  state: "failing",
  consecutive_failures: 4,
});

async function openDatasets(page: Page, url = DATASETS, overrides: Partial<OpsMockState> = {}) {
  const state = await installOpsMock(page, {
    datasets: () => ok({ items: [datasetItem(), SECOND, FAILING] }),
    ...overrides,
  });
  await page.goto(url);
  return state;
}

test.describe("/ops/datasets 그리드", () => {
  test("행·상태 배지·이슈 수·요약을 그린다", async ({ page }) => {
    await openDatasets(page);
    await expect(page.getByRole("heading", { level: 1, name: /데이터셋 신선도/ })).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toContainText("고속도로 돌발");
    await expect(gridRow(page, OTHER_DATASET_KEY)).toContainText("도시공원 표준데이터");
    await expect(gridRow(page, OTHER_DATASET_KEY).getByRole("link", { name: "도시공원 표준데이터 이슈 2건" })).toHaveAttribute(
      "href",
      "/admin/issues?provider_dataset_id=202",
    );
    const summary = filters(page).locator('[data-slot="dataset-freshness-summary"]');
    await expect(summary.locator('[data-count="rows"]')).toHaveText("행 3");
    await expect(summary.locator('[data-count="failing"]')).toHaveText("실패 1");
    await expect(summary.locator('[data-count="never_run"]')).toHaveText("미실행 1");
    await expect(summary.locator('[data-count="issues"]')).toHaveText("이슈 2");
  });

  test("검색·상태 필터가 행을 좁힌다", async ({ page }) => {
    await openDatasets(page);
    await filters(page).getByLabel("검색").fill("도시공원");
    await expect(gridRow(page, OTHER_DATASET_KEY)).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toHaveCount(0);
    await filters(page).getByLabel("검색").fill("");
    await filters(page).getByLabel("상태").selectOption("failing");
    await expect(gridRow(page, "303|*|dataset_wide")).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toHaveCount(0);
    await filters(page).getByLabel("검색").fill("없는 이름");
    await expect(grid(page)).toContainText("조건에 맞는 데이터셋이 없습니다.");
  });

  test("이슈 있음은 열린 이슈가 있는 행만 남긴다", async ({ page }) => {
    await openDatasets(page);
    await filters(page).getByLabel("상태").selectOption("issues");
    await expect(gridRow(page, OTHER_DATASET_KEY)).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toHaveCount(0);
    await expect(gridRow(page, "303|*|dataset_wide")).toHaveCount(0);
  });

  test("진행 중 작업과 최근 종료 작업을 행에서 구분해 실행 타임라인으로 잇는다", async ({ page }) => {
    await openDatasets(page, DATASETS, {
      datasets: () => ok({
        items: [
          datasetItem({ active_work_item: { kind: "update_request", item_id: REQUEST_ID, status: "running", label: "진행 요청" } }),
          datasetItem({
            dataset_key: OTHER_DATASET_KEY, label: "도시공원 표준데이터",
            latest_work_item: { kind: "update_request", item_id: OTHER_REQUEST_ID, status: "done", label: "지난 요청" },
          }),
        ],
      }),
    });
    const active = gridRow(page, DATASET_KEY);
    await expect(active).toContainText("진행 중");
    await expect(active.getByRole("link", { name: "진행 요청" })).toHaveAttribute(
      "href",
      `/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`,
    );
    const latest = gridRow(page, OTHER_DATASET_KEY);
    await expect(latest).toContainText("최근");
    await expect(latest.getByRole("link", { name: "지난 요청" })).toHaveAttribute(
      "href",
      `/ops/pipeline?execution=${encodeURIComponent(`update_request:${OTHER_REQUEST_ID}`)}`,
    );
  });

  test("목록 행에는 지금 갱신만 두고 정책·미리보기는 상세에서 한다", async ({ page }) => {
    await openDatasets(page);
    const actions = gridRow(page, DATASET_KEY).locator('[data-slot="dataset-freshness-actions"]');
    await expect(actions.getByRole("button", { name: "지금 갱신" })).toBeVisible();
    await expect(actions.getByRole("button", { name: "미리보기(dry-run)" })).toBeVisible();
    await expect(gridRow(page, DATASET_KEY).getByRole("button", { name: "정책 저장" })).toHaveCount(0);
    await expect(gridRow(page, DATASET_KEY).getByRole("button", { name: "fixture 미리보기" })).toHaveCount(0);
  });

  test("조회 전용 세션은 행 동작을 그리지 않는다", async ({ page }) => {
    await openDatasets(page, DATASETS, { actions: [] });
    await expect(gridRow(page, DATASET_KEY)).toBeVisible();
    await expect(gridRow(page, DATASET_KEY).getByRole("button", { name: "지금 갱신" })).toHaveCount(0);
  });

  test("Dagster 원천 degrade는 안내로 보이고 표는 유지한다", async ({ page }) => {
    await openDatasets(page, DATASETS, {
      datasets: () => ok({ items: [datasetItem()] }, {
        sources: [{ name: "dagster", status: "unavailable", checked_at: "2026-12-17T02:59:00.000Z" }],
      }),
    });
    const notice = grid(page).locator('[data-slot="ops-source-notice"]');
    await expect(notice).toContainText("일부 원천을 확인하지 못했습니다.");
    await expect(notice.locator('[data-source="dagster"]')).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toBeVisible();
  });

  test("빈 그리드는 등록된 데이터셋이 없다고 알린다", async ({ page }) => {
    await openDatasets(page, DATASETS, { datasets: () => ok({ items: [] }) });
    await expect(grid(page)).toContainText("등록된 데이터셋이 없습니다.");
  });

  test("목록 원천이 확인 불가면 빈 목록을 '없음'으로 보이지 않는다", async ({ page }) => {
    await openDatasets(page, DATASETS, {
      datasets: () => ok({ items: [] }, { sources: [{ name: "map_db", status: "unavailable", checked_at: null }] }),
    });
    await expect(grid(page)).toContainText("원천을 확인하지 못해 목록을 표시하지 않습니다.");
  });

  test("그리드 조회 실패는 오류와 다시 시도를 보인다", async ({ page }) => {
    let fail = true;
    await openDatasets(page, DATASETS, {
      datasets: () => (fail ? problem(500, "INTERNAL") : ok({ items: [datasetItem()] })),
    });
    const error = grid(page).getByRole("alert");
    await expect(error).toContainText("데이터셋 목록을 불러오지 못했습니다.");
    fail = false;
    await error.getByRole("button", { name: "다시 시도" }).click();
    await expect(gridRow(page, DATASET_KEY)).toBeVisible();
  });
});

test.describe("/ops/datasets 상세·딥링크", () => {
  test("행 선택은 URL에 dataset을 남기고 상태·이력(범위·cursor·최근 작업·이벤트)을 연다", async ({ page }) => {
    const state = await openDatasets(page, DATASETS, {
      datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }), {
        scopes: [
          {
            key: "target_grids", label: "target_grids", state: "fresh", consecutive_failures: 0,
            last_success_at: "2026-12-17T00:00:00.000Z", last_failure_at: null, eligible_after: null,
            cursor: { page: 3, grid: "37_127" },
          },
          {
            key: "dataset_wide", label: "dataset_wide", state: "failing", consecutive_failures: 2,
            last_success_at: null, last_failure_at: "2026-12-17T01:00:00.000Z", eligible_after: null, cursor: null,
          },
        ],
        recent_work_items: [workItem({ status: "done", label: "지난 갱신 요청" })],
        recent_events: [opsEvent(1, { event: "provider.page", message: "page 3/9" })],
      })),
    });
    await selectRow(page, DATASET_KEY);
    await expect(page).toHaveURL(new RegExp(`dataset=${encodeURIComponent(DATASET_KEY)}`));
    await expect(detail(page).getByRole("heading", { name: "고속도로 돌발" })).toBeVisible();
    const scopes = detail(page).locator('[data-slot="dataset-detail-scopes"]');
    await expect(scopes.locator('tr[data-scope="target_grids"]')).toBeVisible();
    await expect(scopes.locator('tr[data-scope="dataset_wide"]')).toContainText("2");
    await scopes.getByRole("button", { name: "target_grids cursor JSON 보기" }).click();
    await expect(page.getByRole("dialog")).toContainText("37_127");
    await page.keyboard.press("Escape");
    await expect(detail(page).locator('[data-slot="dataset-detail-work-items"]').getByRole("link", { name: "지난 갱신 요청" }))
      .toHaveAttribute("href", `/ops/pipeline?execution=${encodeURIComponent(`update_request:${REQUEST_ID}`)}`);
    await expect(detail(page).locator('[data-slot="dataset-detail-events"]')).toContainText("page 3/9");
    expect(lastQuery(state, `/v1/ops/freshness/datasets/${DATASET_KEY}`) ?? lastQuery(state, `/v1/ops/freshness/datasets/${encodeURIComponent(DATASET_KEY)}`)).toBeTruthy();
  });

  test("상세에 열린 이슈가 있으면 이슈 화면으로 잇는다", async ({ page }) => {
    await openDatasets(page, datasetUrl(OTHER_DATASET_KEY), {
      datasetDetail: () => ok(datasetDetail(SECOND)),
    });
    await expect(detail(page).getByRole("link", { name: "열린 이슈 2건" })).toHaveAttribute(
      "href",
      "/admin/issues?provider_dataset_id=202",
    );
  });

  test("딥링크 진입 뒤 닫기는 상세를 닫고 URL에서 지운다", async ({ page }) => {
    await openDatasets(page, datasetUrl(DATASET_KEY));
    await expect(detail(page)).toBeVisible();
    await detail(page).getByRole("button", { name: "닫기" }).click();
    await expect(detail(page)).toHaveCount(0);
    await expect(page).not.toHaveURL(/dataset=/);
  });

  test("갱신 동작이 없는 카탈로그 전용 행도 상세가 열린다", async ({ page }) => {
    const catalogOnly = datasetItem({ dataset_key: OTHER_DATASET_KEY, label: "카탈로그 전용", allowed_actions: [] });
    await openDatasets(page, DATASETS, {
      datasets: () => ok({ items: [catalogOnly] }),
      datasetDetail: () => ok(datasetDetail(catalogOnly)),
    });
    await selectRow(page, OTHER_DATASET_KEY);
    await expect(detail(page).getByRole("heading", { name: "카탈로그 전용" })).toBeVisible();
    await expect(detail(page).getByRole("button", { name: "지금 갱신" })).toHaveCount(0);
  });

  test("옛 provider_dataset_id·sync_scope·operation_key 딥링크는 같은 행과 정책 탭을 연다", async ({ page }) => {
    await openDatasets(page, `${DATASETS}?provider_dataset_id=101&sync_scope=dataset_wide&operation_key=krex_refresh&panel=policy`, {
      datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }), { policy_document: policyDocument() })),
    });
    await expect(detail(page).getByRole("heading", { name: "고속도로 돌발" })).toBeVisible();
    await expect(detail(page).getByRole("tab", { name: "갱신 정책" })).toHaveAttribute("aria-selected", "true");
    await expect(gridRow(page, DATASET_KEY)).toHaveAttribute("aria-current", "true");
  });

  test("operation 없는 옛 tuple 딥링크는 그 범위의 유일한 행을 연다", async ({ page }) => {
    await openDatasets(page, `${DATASETS}?provider_dataset_id=101&sync_scope=dataset_wide`);
    await expect(detail(page).getByRole("heading", { name: "고속도로 돌발" })).toBeVisible();
    await expect(gridRow(page, DATASET_KEY)).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("invalid-dataset-deep-link")).toHaveCount(0);
  });

  for (const scenario of [
    { name: "목록에 없는 dataset key", url: datasetUrl("999|*|dataset_wide") },
    { name: "목록에 없는 옛 tuple", url: `${DATASETS}?provider_dataset_id=101&sync_scope=no_such_scope` },
    { name: "잘못된 provider dataset ID", url: `${DATASETS}?provider_dataset_id=abc&sync_scope=dataset_wide` },
  ]) {
    test(`${scenario.name} 딥링크는 다른 행으로 대체하지 않고 상세·조작을 막는다`, async ({ page }) => {
      await openDatasets(page, scenario.url);
      await expect(page.getByTestId("invalid-dataset-deep-link")).toBeVisible();
      await expect(detail(page)).toHaveCount(0);
      await expect(gridRow(page, DATASET_KEY)).not.toHaveAttribute("aria-current", "true");
    });
  }

  test("목록 조회가 실패하면 링크한 상세·조작을 열지 않는다", async ({ page }) => {
    const state = await openDatasets(page, datasetUrl(DATASET_KEY), { datasets: () => problem(500, "INTERNAL") });
    await expect(grid(page).getByRole("alert")).toContainText("데이터셋 목록을 불러오지 못했습니다.");
    await expect(detail(page)).toHaveCount(0);
    expect([...state.queries.keys()].some((path) => path.startsWith("/v1/ops/freshness/datasets/"))).toBe(false);
  });

  test("상세 조회 실패는 오류와 다시 시도를 보인다", async ({ page }) => {
    let fail = true;
    await openDatasets(page, datasetUrl(DATASET_KEY), {
      datasetDetail: (key) => (fail ? problem(500, "INTERNAL") : ok(datasetDetail(datasetItem({ dataset_key: key })))),
    });
    const error = detail(page).getByRole("alert");
    await expect(error).toContainText("데이터셋 상세를 불러오지 못했습니다.");
    fail = false;
    await error.getByRole("button", { name: "다시 시도" }).click();
    await expect(detail(page).getByRole("heading", { name: "고속도로 돌발" })).toBeVisible();
  });

  test("탭 선택은 URL panel로 남는다", async ({ page }) => {
    await openDatasets(page, datasetUrl(DATASET_KEY), {
      datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }), { policy_document: policyDocument() })),
    });
    await detail(page).getByRole("tab", { name: "갱신 정책" }).click();
    await expect(page).toHaveURL(/panel=policy/);
    await detail(page).getByRole("tab", { name: "fixture 미리보기" }).click();
    await expect(page).toHaveURL(/panel=preview/);
  });
});

test.describe("/ops/datasets 갱신 정책", () => {
  async function openPolicy(page: Page, overrides: Partial<OpsMockState> = {}, document = policyDocument()) {
    const state = await openDatasets(page, datasetUrl(DATASET_KEY, "policy"), {
      datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }), { policy_document: document })),
      ...overrides,
    });
    const editor = detail(page).locator('[data-slot="policy-editor"]');
    await expect(editor).toBeVisible();
    return { state, editor };
  }

  test("정책 저장은 기준 revision과 값으로 dataset.policy_update를 보낸다", async ({ page }) => {
    const { state, editor } = await openPolicy(page);
    await expect(editor.locator('[data-slot="policy-editor-revision"]')).toHaveText("기준 revision r3");
    await expect(editor.locator('[data-slot="policy-editor-blocked"]')).toHaveText("바뀐 값이 없습니다.");
    await editor.getByLabel("기대 주기(분)").fill("30");
    await expect(editor.locator('[data-slot="policy-editor-changed"]')).toHaveCount(1);
    await editor.getByRole("button", { name: "정책 저장" }).click();
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toEqual({
      action: "dataset.policy_update",
      target: { kind: "dataset", id: DATASET_KEY },
      params: { expected_revision: "3", values: { expected_interval_minutes: 30, sla_minutes: 120, enabled: true } },
    });
  });

  test("양의 정수가 아닌 값은 저장을 막는다", async ({ page }) => {
    const { state, editor } = await openPolicy(page);
    await editor.getByLabel("기대 주기(분)").fill("0");
    await expect(editor.locator('[data-slot="policy-editor-blocked"]')).toHaveText("입력 오류를 고친 뒤 저장하세요.");
    await expect(editor.getByRole("button", { name: "정책 저장" })).toBeDisabled();
    await editor.getByLabel("기대 주기(분)").fill("1.5");
    await expect(editor.getByText("정수를 입력하세요.")).toBeVisible();
    await expect(editor.getByRole("button", { name: "정책 저장" })).toBeDisabled();
    expect(state.posts).toHaveLength(0);
  });

  test("revision 충돌(거부)은 초안을 남기고 새 revision 기준으로 다시 저장한다", async ({ page }) => {
    let revision = "3";
    let rejectFirst = true;
    const { state, editor } = await openPolicy(page, {
      datasetDetail: (key) => ok(datasetDetail(datasetItem({ dataset_key: key }), {
        policy_document: policyDocument({ revision, values: { expected_interval_minutes: 60, sla_minutes: revision === "3" ? 120 : 240, enabled: true } }),
      })),
      runAction: (post) => {
        if (rejectFirst) {
          rejectFirst = false;
          revision = "4";
          return outcome(post, "rejected", { reason_code: "REVISION_CONFLICT" });
        }
        return outcome(post, "accepted");
      },
    });
    await editor.getByLabel("기대 주기(분)").fill("30");
    await editor.getByRole("button", { name: "정책 저장" }).click();
    await confirmButton(page).click();
    await expect(editor).toContainText("그 사이 다른 변경이 저장됐습니다.");
    // 화면을 다시 읽으면 서버 revision이 바뀌어 충돌 안내가 뜬다 — 초안(30)은 남는다.
    await page.getByRole("button", { name: "새로고침" }).first().click();
    const conflict = editor.locator('[data-slot="policy-editor-conflict"]');
    await expect(conflict).toBeVisible();
    await expect(editor.getByLabel("기대 주기(분)")).toHaveValue("30");
    await conflict.getByRole("button", { name: "내 변경만 유지하고 새 값 기준으로" }).click();
    await expect(editor.locator('[data-slot="policy-editor-revision"]')).toHaveText("기준 revision r4");
    await expect(editor.getByLabel("SLA(분)")).toHaveValue("240");
    await editor.getByRole("button", { name: "정책 저장" }).click();
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(2);
    expect(state.posts[1]?.body).toMatchObject({
      params: { expected_revision: "4", values: { expected_interval_minutes: 30, sla_minutes: 240 } },
    });
  });

  test("편집할 수 없는 정책(orphan·mutable=false)은 값을 보이되 저장을 막는다", async ({ page }) => {
    const { state, editor } = await openPolicy(page, {}, policyDocument({ editable: false, disabled_reason: "NOT_EDITABLE" }));
    await expect(editor.getByLabel("기대 주기(분)")).toHaveValue("60");
    await expect(editor.getByLabel("기대 주기(분)")).toBeDisabled();
    await expect(editor.locator('[data-slot="policy-editor-blocked"]')).toHaveText("편집할 수 없는 항목입니다.");
    expect(state.posts).toHaveLength(0);
  });

  test("정책 저장 권한이 없으면 저장 버튼을 잠근다", async ({ page }) => {
    const { editor } = await openPolicy(page, {
      actions: ["dataset.refresh", "x.map.dataset_preview"],
    });
    await editor.getByLabel("기대 주기(분)").fill("30");
    await expect(editor.getByRole("button", { name: "정책 저장" })).toBeDisabled();
    await expect(editor.locator('[data-slot="policy-editor-blocked"]')).toHaveText("정책을 저장할 권한이 없습니다.");
  });
});

test.describe("/ops/datasets fixture 미리보기", () => {
  test("fixture 미리보기는 dry-run 전용 x.map.dataset_preview를 보내고 결과를 그린다", async ({ page }) => {
    const state = await openDatasets(page, datasetUrl(DATASET_KEY, "preview"), {
      runAction: (post) => outcome(post, "accepted", { effect: { preview: { features: 3, sample: "고속도로 돌발 샘플" } } }),
    });
    const panel = page.getByTestId("dataset-preview-panel");
    await expect(panel).toContainText("외부 provider 호출은 없다");
    await panel.getByRole("button", { name: "fixture 미리보기" }).click();
    await expect(panel).toContainText("고속도로 돌발 샘플");
    expect(state.posts[0]?.body).toMatchObject({
      action: "x.map.dataset_preview",
      target: { kind: "dataset", id: DATASET_KEY },
      dry_run: true,
    });
  });

  test("미리보기 동작이 없으면(capability 미지원) 실행 버튼 없이 안내한다", async ({ page }) => {
    await openDatasets(page, datasetUrl(DATASET_KEY, "preview"), {
      actions: ["dataset.refresh", "dataset.policy_update"],
    });
    await expect(detail(page)).toContainText("미리보기 권한이 없습니다.");
    await expect(detail(page).getByRole("button", { name: "fixture 미리보기" })).toHaveCount(0);
  });
});

test.describe("/ops/datasets 지금 갱신", () => {
  const rowActions = (page: Page) => gridRow(page, DATASET_KEY).locator('[data-slot="dataset-freshness-actions"]');

  test("지금 갱신은 dataset.refresh 하나를 멱등 키와 함께 보내고 목록을 다시 읽는다", async ({ page }) => {
    const state = await openDatasets(page, DATASETS, {
      runAction: (post) => outcome(post, "accepted", { effect: { work_item: { kind: "update_request", item_id: OTHER_REQUEST_ID } } }),
    });
    const before = state.queries.get("/v1/ops/freshness/datasets")?.length ?? 0;
    await rowActions(page).getByRole("button", { name: "지금 갱신" }).click();
    await expect(page.getByRole("alertdialog")).toContainText("고속도로 돌발 데이터셋을 지금 다시 수집합니다.");
    await confirmButton(page).click();
    await expect.poll(() => state.posts.length).toBe(1);
    expect(state.posts[0]?.body).toEqual({ action: "dataset.refresh", target: { kind: "dataset", id: DATASET_KEY } });
    expect(state.posts[0]?.idempotencyKey).toMatch(/^[0-9a-f-]{36}$/i);
    await expect(rowActions(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "accepted");
    await expect.poll(() => state.queries.get("/v1/ops/freshness/datasets")?.length ?? 0).toBeGreaterThan(before);
  });

  test("응답 유실은 같은 키와 같은 본문으로 한 요청만 다시 보낸다", async ({ page }) => {
    let failures = 1;
    const state = await openDatasets(page, DATASETS, {
      runAction: (post) => (failures-- > 0 ? problem(502, "BAD_GATEWAY") : outcome(post, "accepted")),
    });
    await rowActions(page).getByRole("button", { name: "지금 갱신" }).click();
    await confirmButton(page).click();
    await expect(rowActions(page).locator('[data-slot="ops-action-status"]')).toContainText("요청을 보내지 못했습니다.");
    await rowActions(page).getByRole("button", { name: "다시 시도" }).first().click();
    await expect.poll(() => state.posts.length).toBe(2);
    expect(state.posts[1]?.idempotencyKey).toBe(state.posts[0]?.idempotencyKey);
    expect(state.posts[1]?.body).toEqual(state.posts[0]?.body);
  });

  test("잠금(막힘) 결과는 이유 코드를 문구로 보인다", async ({ page }) => {
    await openDatasets(page, DATASETS, {
      runAction: (post) => outcome(post, "blocked", { reason_code: "COOLDOWN" }),
    });
    await rowActions(page).getByRole("button", { name: "지금 갱신" }).click();
    await confirmButton(page).click();
    await expect(rowActions(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "blocked");
    await expect(rowActions(page)).toContainText("대기 시간이 끝나지 않았습니다.");
  });

  test("같은 범위의 활성 요청 재사용(unchanged)은 변경 없음으로 알린다", async ({ page }) => {
    await openDatasets(page, DATASETS, {
      runAction: (post) => outcome(post, "unchanged", { effect: { work_item: { kind: "update_request", item_id: REQUEST_ID } } }),
    });
    await rowActions(page).getByRole("button", { name: "지금 갱신" }).click();
    await confirmButton(page).click();
    await expect(rowActions(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "unchanged");
  });

  test("접수 뒤 목록이 같은 스냅샷이면 같은 갱신을 다시 보내지 않는다", async ({ page }) => {
    const state = await openDatasets(page);
    await rowActions(page).getByRole("button", { name: "지금 갱신" }).click();
    await confirmButton(page).click();
    await expect(rowActions(page).locator('[data-slot="ops-action-result"]')).toHaveAttribute("data-value", "accepted");
    await expect(rowActions(page).locator('[data-slot="ops-action-awaiting-refresh"]')).toBeVisible();
    await expect(rowActions(page).getByRole("button", { name: "지금 갱신" })).toBeDisabled();
    expect(state.posts).toHaveLength(1);
  });

  test("미리보기(dry-run)는 효과 없이 계획을 보인다", async ({ page }) => {
    const state = await openDatasets(page, DATASETS, {
      runAction: (post) => outcome(post, "accepted", { effect: { plan: { members: 1, scope: "dataset_wide" } } }),
    });
    await rowActions(page).getByRole("button", { name: "미리보기(dry-run)" }).click();
    await confirmButton(page).click();
    await expect(rowActions(page).locator('[data-slot="dataset-freshness-plan"]')).toContainText("dataset_wide");
    expect(state.posts[0]?.body).toMatchObject({ action: "dataset.refresh", dry_run: true });
  });

  for (const reason of [
    { code: "COOLDOWN", text: "대기 시간이 끝나지 않았습니다." },
    { code: "ALREADY_RUNNING", text: "이미 실행 중입니다." },
    { code: "RECOVERY_NEEDS_OPERATOR", text: "자동 복구가 안전하지 않아 운영자 확인이 필요합니다." },
  ]) {
    test(`서버가 막은 갱신(${reason.code})은 사유와 함께 비활성`, async ({ page }) => {
      await openDatasets(page, DATASETS, {
        datasets: () => ok({
          items: [datasetItem({
            allowed_actions: [
              { action: "dataset.refresh", tier: 1, dry_run: false, disabled_reason: reason.code },
              { action: "dataset.refresh", tier: 1, dry_run: true, disabled_reason: reason.code },
            ],
          })],
        }),
      });
      const refresh = rowActions(page).getByRole("button", { name: "지금 갱신" });
      await expect(refresh).toBeDisabled();
      await expect(refresh).toHaveAccessibleDescription(reason.text);
    });
  }
});
