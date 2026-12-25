import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { CAPABILITIES, closeMainMenu, fullMenuAccess, openMainMenu } from "./menu-access";
import { installInertOpsLiveWebSocket } from "./ws-isolation";
import { bffApiPath } from "./bff-api-path";

// 손으로 쓴 record shape 대신 **생성된 OpenAPI 스키마**에 바인딩한다(admin-ops.spec 패턴).
// 백엔드 DTO가 바뀌면 mock factory가 타입 불일치로 컴파일 실패 → mock-실계약 drift 감지.
type Meta = components["schemas"]["Meta"];
type PageMeta = components["schemas"]["PageMeta"];
type PublicHealthResponse = components["schemas"]["PublicHealthResponse"];
type PublicVersionResponse = components["schemas"]["PublicVersionResponse"];
type OpsMetricsResponse = components["schemas"]["OpsMetricsResponse"];
type OpsMetricsData = components["schemas"]["OpsMetricsData"];
type PipelineOverviewResponse =
  components["schemas"]["PipelineOverviewResponse"];
type PipelineExecutionsListResponse =
  components["schemas"]["PipelineExecutionsListResponse"];
type PipelineExecutionRootRecord =
  components["schemas"]["PipelineExecutionRootRecord"];
type DedupReviewListResponse =
  components["schemas"]["DedupReviewListResponse"];
type DedupReviewListMeta = DedupReviewListResponse["meta"];
type DedupReviewRecord = components["schemas"]["DedupReviewRecord"];
type DedupFeatureRecord = components["schemas"]["DedupFeatureRecord"];

const MOCK_NOW = "2026-06-08T00:00:00.000Z";
const IMPORT_JOB_ID = "import-job-0123456789abcdef-home";
const UPDATE_REQUEST_ID = "update-request-0123456789abcdef-home";
const PROJECTED_JOB_ID = "projected-job-0123456789abcdef-home";
const DEDUP_REVIEW_ID = "dedup-review-0123456789abcdef-home";

// ── 공용 헬퍼 ────────────────────────────────────────────────────────────────

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function cursorListMeta(pageSize: number, requestId: string): Meta {
  // docs/architecture/rest-api.md §1.4/§3.3 — cursor 목록의 next_cursor는 항상 존재, null=소진.
  const page: PageMeta = { next_cursor: null, page_size: pageSize, total: null };
  return { duration_ms: 1, page, request_id: requestId };
}

function offsetListMeta(pageSize: number, requestId: string): DedupReviewListMeta {
  return {
    duration_ms: 1,
    page: { page_size: pageSize, total: null },
    request_id: requestId,
  };
}

function simpleMeta(requestId: string): Meta {
  return { duration_ms: 1, request_id: requestId };
}

// ── 스키마 바인딩 factory ─────────────────────────────────────────────────────

function makeHealth(
  overrides: Partial<components["schemas"]["HealthData"]> = {},
): PublicHealthResponse {
  return {
    data: { service: "kor-travel-map-api", status: "ok", ...overrides },
    meta: simpleMeta("e2e-home-health"),
  };
}

function makeVersion(
  overrides: Partial<components["schemas"]["VersionData"]> = {},
): PublicVersionResponse {
  return {
    data: {
      commit: "deadbeef",
      kor_travel_map_version: "2.0.0",
      openapi_version: "1.0.0",
      version: "1.2.3",
      ...overrides,
    },
    meta: simpleMeta("e2e-home-version"),
  };
}

function makeMetrics(overrides: Partial<OpsMetricsData> = {}): OpsMetricsResponse {
  const data: OpsMetricsData = {
    checked_at: MOCK_NOW,
    data_integrity_issues: {
      by_severity: { warning: 4, critical: 3 },
      by_status: { open: 7 },
      by_type: { missing_address: 7 },
      open_total: 7,
    },
    dedup_fp_stats: {
      confirmed: 5,
      fp_rate: 0.1,
      ignored: 1,
      pending: 6,
      precision: 0.9,
      rejected: 2,
      resolved: 8,
    },
    dedup_queue_by_status: { pending: 6, resolved: 3 },
    features_active: 30,
    features_by_kind: { place: 40, event: 2 },
    features_inactive: 12,
    features_total: 42,
    import_jobs_by_status: { queued: 1, running: 2 },
    latest_consistency_report: null,
    source_records_by_provider: { "python-knps-api": 100 },
    ...overrides,
  };
  return { data, meta: simpleMeta("e2e-home-metrics") };
}

function makePipelineOverview(): PipelineOverviewResponse {
  return {
    data: {
      active_operations: 3,
      checked_at: MOCK_NOW,
      dagster: {
        dagster_url: "http://dagster:12702",
        graphql_url: "http://dagster:12702/graphql",
        recent_runs: [],
        schedule_count: 1,
        sensor_count: 0,
        status: "ok",
      },
      failed_operations_24h: 1,
      operations_by_status: { done: 7, queued: 1, running: 2 },
    },
    meta: simpleMeta("e2e-home-pipeline"),
  };
}

function makeUpdateRequestExecution(): PipelineExecutionRootRecord {
  return {
    ...makeImportExecution(),
    detail_url: `/v1/ops/pipeline/executions/update_request/${UPDATE_REQUEST_ID}`,
    id: UPDATE_REQUEST_ID,
    kind: "update_request",
    progress: null,
    projected_job: {
      ...makeImportExecution().projected_job,
      detail_url: `/v1/ops/pipeline/executions/import_job/${PROJECTED_JOB_ID}`,
      id: PROJECTED_JOB_ID,
      job_kind: "provider_refresh",
      progress: 75,
    },
    requested_job_id: PROJECTED_JOB_ID,
  };
}

function makeImportExecution(
  overrides: Partial<PipelineExecutionRootRecord> = {},
): PipelineExecutionRootRecord {
  return {
    cancellation: null,
    created_at: MOCK_NOW,
    current_stage: "load",
    dagster_run_id: "dagster-run-home",
    dagster_run_status: "STARTED",
    detail_url: `/v1/ops/pipeline/executions/import_job/${IMPORT_JOB_ID}`,
    error_message: null,
    finished_at: null,
    id: IMPORT_JOB_ID,
    kind: "import_job",
    linked_job_count: 1,
    operation_key: "mock_operation",
    operator: null,
    priority: null,
    progress: 50,
    projected_job: {
      created_at: MOCK_NOW,
      current_stage: "load",
      dagster_run_id: "dagster-run-home",
      dagster_run_status: "STARTED",
      depth: 0,
      detail_url: `/v1/ops/pipeline/executions/import_job/${IMPORT_JOB_ID}`,
      error_message: null,
      finished_at: null,
      id: IMPORT_JOB_ID,
      job_kind: "festival_sync",
      load_batch_id: null,
      operation_key: "mock_operation",
      parent_job_id: null,
      progress: 50,
      started_at: MOCK_NOW,
      status: "running",
      trigger_kind: "manual",
    },
    provider_datasets: [
      {
        dataset_key: "mock_dataset",
        operation_member_id: IMPORT_JOB_ID,
        provider: "mock-provider",
        provider_dataset_id: 801,
        status: "running",
        sync_scope: "dataset_wide",
        operation_key: "e2e_refresh",
      },
    ],
    requested_job_id: null,
    run_mode: null,
    scope_type: null,
    started_at: MOCK_NOW,
    status: "running",
    trigger_kind: "manual",
    ...overrides,
  };
}

function makeImportExecutionsList(
  items: PipelineExecutionRootRecord[],
): PipelineExecutionsListResponse {
  return {
    data: { canonical_url: "/v1/ops/pipeline/executions", items },
    meta: cursorListMeta(8, "e2e-home-pipeline-executions"),
  };
}

function makeDedupFeature(
  overrides: Partial<DedupFeatureRecord> = {},
): DedupFeatureRecord {
  return {
    category: "02020101",
    dataset_key: "mock_dataset",
    feature_id: "mock-provider::mock-dataset::dedup-a",
    kind: "place",
    lat: 37.5665,
    lon: 126.978,
    name: "Feature A",
    provider: "python-knps-api",
    ...overrides,
  };
}

function makeDedupReview(
  overrides: Partial<DedupReviewRecord> = {},
): DedupReviewRecord {
  return {
    category_score: 1,
    created_at: MOCK_NOW,
    decision_reason: null,
    distance_m: 12.3,
    feature_a: makeDedupFeature({ name: "Feature A" }),
    feature_b: makeDedupFeature({
      feature_id: "mock-provider::mock-dataset::dedup-b",
      name: "Feature B",
    }),
    name_score: 0.95,
    review_id: DEDUP_REVIEW_ID,
    reviewed_at: null,
    reviewed_by: null,
    spatial_score: 0.88,
    status: "pending",
    total_score: 2.7,
    ...overrides,
  };
}

function makeDedupList(items: DedupReviewRecord[]): DedupReviewListResponse {
  return { data: { items }, meta: offsetListMeta(6, "e2e-home-dedup") };
}

// ── 라우트 mock 설치 ─────────────────────────────────────────────────────────
//
// 홈은 health/version/metrics/pipeline overview+executions/dedup-reviews를
// GET으로 호출한다. method + pathname을 가드해 다른 sub-request를 오배달하지 않는다.

function isRoutePassthrough(route: Route): boolean {
  const request = route.request();
  const url = new URL(request.url());
  return (
    request.resourceType() === "document" ||
    url.pathname.startsWith("/_next/") ||
    url.pathname === "/favicon.ico" ||
    url.searchParams.has("_rsc")
  );
}

async function routeHealth(page: Page, handler: (route: Route) => Promise<void>) {
  await page.route("**/health**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/health") {
      throw new Error(`Unhandled home health route: ${request.method()} ${apiPath}`);
    }
    await handler(route);
  });
}

async function routeVersion(page: Page, handler: (route: Route) => Promise<void>) {
  await page.route("**/version**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/version") {
      throw new Error(
        `Unhandled home version route: ${request.method()} ${apiPath}`,
      );
    }
    await handler(route);
  });
}

async function routeMetrics(page: Page, handler: (route: Route) => Promise<void>) {
  await page.route("**/v1/ops/metrics**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/v1/ops/metrics") {
      throw new Error(
        `Unhandled home metrics route: ${request.method()} ${apiPath}`,
      );
    }
    await handler(route);
  });
}

async function routePipelineExecutions(
  page: Page,
  handler: (route: Route) => Promise<void>,
) {
  await page.route("**/v1/ops/pipeline/executions**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/v1/ops/pipeline/executions") {
      throw new Error(
        `Unhandled home pipeline executions route: ${request.method()} ${apiPath}`,
      );
    }
    expect(new URL(request.url()).searchParams.get("kind")).toBeNull();
    await handler(route);
  });
}

async function routePipeline(
  page: Page,
  handler: (route: Route) => Promise<void>,
) {
  await page.route("**/v1/ops/pipeline/overview**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/v1/ops/pipeline/overview") {
      throw new Error(
        `Unhandled home pipeline route: ${request.method()} ${apiPath}`,
      );
    }
    await handler(route);
  });
}

async function routeDedup(page: Page, handler: (route: Route) => Promise<void>) {
  await page.route("**/v1/admin/features/dedup-reviews**", async (route) => {
    if (isRoutePassthrough(route)) {
      await route.continue();
      return;
    }
    const request = route.request();
    const apiPath = bffApiPath(request.url());
    if (
      request.method() !== "GET" ||
      apiPath !== "/v1/admin/features/dedup-reviews"
    ) {
      throw new Error(`Unhandled home dedup route: ${request.method()} ${apiPath}`);
    }
    await handler(route);
  });
}

async function mockHomeHappyPath(page: Page) {
  await routeHealth(page, (route) => fulfillJson(route, makeHealth()));
  await routeVersion(page, (route) => fulfillJson(route, makeVersion()));
  await routeMetrics(page, (route) => fulfillJson(route, makeMetrics()));
  await routePipeline(page, (route) =>
    fulfillJson(route, makePipelineOverview()),
  );
  await routePipelineExecutions(page, (route) =>
    fulfillJson(
      route,
      makeImportExecutionsList([
        makeUpdateRequestExecution(),
        makeImportExecution(),
      ]),
    ),
  );
  await routeDedup(page, (route) =>
    fulfillJson(route, makeDedupList([makeDedupReview()])),
  );
}

// 전체 권한에서 기대하는 메뉴를 실제 구현과 독립적으로 검증한다.
const NAV_ITEMS: ReadonlyArray<{ label: string; href: string }> = [
  { label: "홈", href: "/" },
  // [Feature 관리]
  { label: "Feature 지도", href: "/features" },
  { label: "Feature 목록", href: "/admin/features" },
  { label: "중복 검토", href: "/admin/features/dedup-reviews" },
  { label: "수동/provider 중복 판정", href: "/admin/manual-provider-dedup" },
  { label: "보강 검토", href: "/admin/features/enrichment-reviews" },
  { label: "AI 장소 조사", href: "/admin/ai-research" },
  { label: "이슈", href: "/admin/issues" },
  { label: "큐레이션 관리", href: "/admin/features/curated" },
  { label: "큐레이션 후보 검토", href: "/admin/curations/candidates" },
  { label: "큐레이션 지도", href: "/curated-features" },
  // [수집 파이프라인]
  { label: "운영 개요", href: "/ops" },
  { label: "Dagster 카탈로그", href: "/ops/dagster" },
  { label: "스케줄·센서", href: "/ops/pipeline?tab=schedules" },
  { label: "수집 일정", href: "/ops/collections" },
  { label: "데이터셋 신선도", href: "/ops/datasets" },
  { label: "자원·실시간 지표", href: "/ops/resources" },
  // [모니터링]
  { label: "API 호출", href: "/ops/logs?tab=api" },
  { label: "로그·요청 타임라인", href: "/ops/logs" },
  // [지도 데이터]
  { label: "파이프라인", href: "/ops/pipeline" },
  { label: "오프라인 업로드", href: "/admin/offline-uploads" },
  { label: "POI 캐시 대상", href: "/admin/poi-cache-targets" },
  { label: "캐시 전파 스트림", href: "/ops/cache-target-streams" },
  { label: "geo 릴리스", href: "/admin/ops/geo-releases" },
  { label: "정합성 점검", href: "/ops/consistency" },
  // [시스템]
  { label: "파일 관리", href: "/admin/files" },
  { label: "백업", href: "/admin/backups" },
  { label: "설정", href: "/admin/settings" },
  { label: "API 점검", href: "/admin/api-test" },
  { label: "로그인·관리자 감사", href: "/admin/settings/audit" },
  { label: "비밀번호·키", href: "/admin/settings/credentials" },
];

// nav 그룹 헤더(비링크) — NAV_GROUPS의 그룹명.
const NAV_GROUP_HEADERS = [
  "Feature 관리",
  "수집 파이프라인",
  "모니터링",
  "지도 데이터",
  "시스템",
  "보안·감사",
] as const;

test.describe("home page (/) — nav + metric/status depth", () => {
  test.beforeEach(async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await page.route(CAPABILITIES, fullMenuAccess);
  });

  for (const viewport of [
    { name: "desktop", width: 1280, height: 800, columns: 4 },
    { name: "tablet", width: 768, height: 1024, columns: 2 },
    { name: "mobile", width: 390, height: 844, columns: 1 },
  ] as const) {
    test(`${viewport.name}: admin shell/nav와 홈 metric 밀도를 유지`, async ({
      page,
    }) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await mockHomeHappyPath(page);
      await page.goto("/");

      await expect(
        page.getByRole("heading", { level: 1, name: "개요 - 홈" }),
      ).toBeVisible();
      // 공통 AdminShell(@kor-travel/ui 0.2.3): lg(1024px) 이상은 좌측 rail, 그 미만은
      // 상단 바 메뉴 버튼으로 여는 좌측 drawer다. 어느 쪽이든 메뉴는 세로 목록이다.
      const isDesktop = viewport.columns === 4;
      const sidebarToggle = page.getByRole("button", {
        name: "좌측 메뉴 접기",
      });
      const menuButton = page.locator('[data-slot="admin-shell-menu-button"]');
      if (isDesktop) {
        await expect(sidebarToggle).toBeVisible();
        await expect(menuButton).toBeHidden();
      } else {
        await expect(sidebarToggle).toBeHidden();
        // 닫힌 drawer의 메뉴는 화면에 없다 — 화면 폭을 본문에 쓴다.
        await expect(page.getByRole("navigation", { name: "주요 메뉴" })).toHaveCount(0);
        await menuButton.click();
      }
      const navigation = isDesktop
        ? page.getByRole("navigation", { name: "주요 메뉴" })
        : page.getByRole("dialog").getByRole("navigation", { name: "주요 메뉴" });
      await expect(navigation.getByRole("link")).toHaveCount(NAV_ITEMS.length);
      await expect(
        navigation.getByRole("link", { name: "파이프라인", exact: true }),
      ).toBeVisible();
      await expect(
        navigation.getByRole("link", { name: "데이터셋 신선도", exact: true }),
      ).toBeVisible();

      const navDirection = await navigation.evaluate(
        (element) => window.getComputedStyle(element).flexDirection,
      );
      expect(navDirection).toBe("column");
      if (!isDesktop) {
        await page.keyboard.press("Escape");
        await expect(page.getByRole("dialog")).toHaveCount(0);
      }

      // 요약 KPI는 StatStrip의 4 stat — 각 stat testid로 잡아 밀도(컬럼 수)를 잰다
      // (home-client.tsx `HOME_STAT_COLUMNS`: 모바일 1 · 태블릿 2 · 데스크톱 4).
      const metricCards = [
        "home-stat-features",
        "home-stat-pipeline",
        "home-stat-dedup",
        "home-stat-issues",
      ].map((testId) => page.getByTestId(testId));
      const boxes = await Promise.all(
        metricCards.map((card) => card.boundingBox()),
      );
      const positions = boxes.filter(
        (box): box is NonNullable<typeof box> => box !== null,
      );
      expect(positions).toHaveLength(4);
      const rowCounts = Array.from(
        new Set(positions.map((box) => Math.round(box.y))),
        (rowY) =>
          positions.filter((box) => Math.round(box.y) === rowY).length,
      );
      expect(rowCounts).toEqual(
        Array.from({ length: 4 / viewport.columns }, () => viewport.columns),
      );

      const documentWidth = await page.evaluate(
        () => document.documentElement.scrollWidth,
      );
      expect(documentWidth).toBeLessThanOrEqual(viewport.width);
    });
  }

  test("전체 권한에서 각 메뉴의 그룹과 링크 경로가 일치한다", async ({
    page,
  }) => {
    await mockHomeHappyPath(page);
    await page.goto("/");

    const navigation = await openMainMenu(page);
    await expect(navigation).toBeVisible();

    for (const { label, href } of NAV_ITEMS) {
      // nav로 scope — 로고와 body의 동일 label 링크 충돌을 피한다.
      const link = navigation.getByRole("link", { name: label, exact: true });
      await expect(link).toBeVisible();
      await expect(link).toHaveAttribute("href", href);
    }

    await expect(navigation.getByRole("link")).toHaveCount(NAV_ITEMS.length);

    // 그룹 헤더(비링크)가 렌더된다 — 작업 지향 nav 그룹.
    for (const header of NAV_GROUP_HEADERS) {
      await expect(
        navigation.getByText(header, { exact: true }),
      ).toBeVisible();
    }
  });

  test("metric/status 카드가 happy-path payload에서 렌더", async ({ page }) => {
    // 6개 canonical 라우트를 모두 page.goto 전에 mock.
    await routeHealth(page, (route) => fulfillJson(route, makeHealth()));
    await routeVersion(page, (route) => fulfillJson(route, makeVersion()));
    await routeMetrics(page, (route) => fulfillJson(route, makeMetrics()));
    await routePipeline(page, (route) =>
      fulfillJson(route, makePipelineOverview()),
    );
    await routePipelineExecutions(page, (route) =>
      fulfillJson(
        route,
        makeImportExecutionsList([
          makeUpdateRequestExecution(),
          makeImportExecution(),
        ]),
      ),
    );
    await routeDedup(page, (route) =>
      fulfillJson(route, makeDedupList([makeDedupReview()])),
    );

    await page.goto("/");

    await expect(
      page.getByRole("heading", { level: 1, name: "개요 - 홈" }),
    ).toBeVisible();

    // ── 요약 KPI (StatStrip — 라벨은 dt 안의 딥링크, 값 단언은 stat testid로 scope) ──
    const cards = page.locator('[data-slot="card"]');
    const featuresStat = page.getByTestId("home-stat-features");
    await expect(
      featuresStat.getByRole("link", { name: "Feature", exact: true }),
    ).toBeVisible();
    // features_total=42 → value cell "42"
    await expect(featuresStat.getByText("42", { exact: true })).toBeVisible();
    // caption: 30 active / 12 inactive
    await expect(featuresStat.getByText("활성 30 / 비활성 12")).toBeVisible();

    // Pipeline stat: canonical operations_by_status 합(7+1+2=10).
    const importJobsStat = page.getByTestId("home-stat-pipeline");
    await expect(importJobsStat.getByText("10", { exact: true })).toBeVisible();
    await expect(importJobsStat.getByText("3건 진행 중")).toBeVisible();

    // Dedup queue stat: dedup_queue_by_status 합(6+3=9) + pending caption.
    const dedupQueueStat = page.getByTestId("home-stat-dedup");
    await expect(dedupQueueStat.getByText("9", { exact: true })).toBeVisible();
    await expect(dedupQueueStat.getByText("대기 6건")).toBeVisible();

    // Issues stat: data_integrity_issues.open_total = 7.
    const issuesStat = page.getByTestId("home-stat-issues");
    await expect(issuesStat.getByText("7", { exact: true })).toBeVisible();

    // stat 라벨은 해당 관리 화면으로 딥링크된다(개편 B 크로스링크).
    await expect(
      featuresStat.getByRole("link", { name: "Feature", exact: true }),
    ).toHaveAttribute("href", "/admin/features");
    await expect(
      importJobsStat.getByRole("link", {
        name: "파이프라인 작업",
        exact: true,
      }),
    ).toHaveAttribute("href", "/ops/pipeline");
    await expect(
      dedupQueueStat.getByRole("link", { name: "중복 검수", exact: true }),
    ).toHaveAttribute("href", "/admin/features/dedup-reviews");
    await expect(
      issuesStat.getByRole("link", { name: "이슈", exact: true }),
    ).toHaveAttribute("href", "/admin/issues");

    // ── 최근 pipeline root 테이블 ──
    await expect(
      page.getByRole("heading", { name: "최근 파이프라인 실행" }),
    ).toBeVisible();
    for (const column of ["실행", "kind", "status", "progress", "updated"]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
    const jobRow = page.getByRole("row", { name: /import_job/ });
    await expect(jobRow).toBeVisible();
    await expect(jobRow.getByText("실행중", { exact: true })).toBeVisible();
    // shortId(job_id) — font-mono 텍스트.
    await expect(jobRow.getByText("import-job-0", { exact: false })).toBeVisible();
    const requestRow = page.getByRole("row", { name: /update_request/ });
    await expect(requestRow.getByText("update-reque", { exact: false })).toBeVisible();
    await expect(requestRow.getByText("-", { exact: true })).toBeVisible();
    await expect(requestRow.getByText("projected-job", { exact: false })).toHaveCount(0);

    // ── Backend status 카드 (Backend Card로 scope — Dagster StatusBadge 충돌 회피) ──
    const backendCard = page.getByTestId("service-backend");
    await expect(backendCard.getByText("정상", { exact: true })).toBeVisible();
    await expect(backendCard.getByText("admin 1.2.3")).toBeVisible();
    await expect(backendCard.getByText("map 2.0.0")).toBeVisible();

    // ── Dagster status 카드 ──
    const dagsterCard = page.getByTestId("service-dagster");
    await expect(dagsterCard.getByText("0 recent runs")).toBeVisible();
    await expect(dagsterCard.getByText("1 schedules")).toBeVisible();
    await expect(
      dagsterCard.getByRole("link", { name: "작업 자동화" }),
    ).toHaveAttribute("href", "/ops/pipeline?tab=schedules");
    const dagsterLink = page.getByRole("link", {
      name: "Dagster",
      exact: true,
    });
    await expect(dagsterLink).toHaveAttribute("target", "_blank");
    await expect(dagsterLink).toHaveAttribute("rel", "noreferrer");
    const dagsterHref = await dagsterLink.getAttribute("href");
    expect(dagsterHref).not.toBeNull();
    expect(["http:", "https:"]).toContain(
      new URL(dagsterHref as string).protocol,
    );
    // 공유 webserver에서도 Map code location 화면으로 간다.
    expect(new URL(dagsterHref as string).pathname).toMatch(
      /\/locations\/kortravelmap\.dagster\.definitions$/,
    );

    // ── Dedup pending 카드 ──
    const dedupPendingCard = cards.filter({
      has: page.getByRole("heading", { name: "중복 검수 대기", exact: true }),
    });
    const dedupLink = dedupPendingCard.getByRole("link", {
      name: /Feature A \/ Feature B/,
    });
    await expect(dedupLink).toBeVisible();
    await expect(dedupLink).toHaveAttribute("href", "/admin/features/dedup-reviews");
  });

  test("health/metrics/pipeline 5xx → destructive alert + 카드 degrade, shell 생존", async ({
    page,
  }) => {
    await routeHealth(page, (route) =>
      fulfillJson(route, { detail: "boom" }, 500),
    );
    await routeMetrics(page, (route) =>
      fulfillJson(route, { detail: "boom" }, 500),
    );
    await routePipeline(page, (route) =>
      fulfillJson(route, { detail: "boom" }, 500),
    );
    // version은 200 — partial failure 회복력 증명.
    await routeVersion(page, (route) => fulfillJson(route, makeVersion()));
    await routePipelineExecutions(page, (route) =>
      fulfillJson(route, { detail: "boom" }, 500),
    );
    await routeDedup(page, (route) => fulfillJson(route, makeDedupList([])));

    await page.goto("/");

    // destructive Alert만 role=alert (default Alert는 role=status) — house gotcha.
    const alert = page.getByRole("alert");
    await expect(alert).toBeVisible();
    await expect(
      alert.filter({ hasText: "운영 summary 확인 필요" }),
    ).toBeVisible();

    // shell 생존: heading level1 + nav가 4/6 query 실패에도 렌더.
    await expect(
      page.getByRole("heading", { level: 1, name: "개요 - 홈" }),
    ).toBeVisible();
    const menu = await openMainMenu(page);
    await expect(menu).toBeVisible();
    // 서랍으로 연 메뉴는 뒤의 본문을 가리므로 닫고 본다.
    await closeMainMenu(page);

    const cards = page.locator('[data-slot="card"]');

    // metric value cells → formatCount(null)=NULL_GLYPH("—", M36: 가짜 0 금지).
    // 네 stat이 한 StatStrip을 공유하므로 소유 stat testid로 scope한다.
    await expect(
      page.getByTestId("home-stat-features").getByText("—", { exact: true }),
    ).toBeVisible();

    // 숫자의 첫 칸은 아래 카드의 제목과 같은 자리에서, 안내의 단추는 글과 같은 자리에서 시작한다.
    const [stat, heading] = await Promise.all([
      page.getByTestId("home-stat-features").getByText("Feature", { exact: true }).boundingBox(),
      page.getByRole("heading", { name: "최근 파이프라인 실행" }).boundingBox(),
    ]);
    expect(stat!.x).toBeCloseTo(heading!.x, 0);
    const notice = page.getByRole("alert").filter({ hasText: "운영 summary 확인 필요" });
    const [title, retry] = await Promise.all([
      notice.locator('[data-slot="alert-title"]').boundingBox(),
      notice.getByRole("button", { name: "다시 시도" }).boundingBox(),
    ]);
    expect(retry!.x).toBeCloseTo(title!.x, 0);
    expect(retry!.y).toBeGreaterThan(title!.y);

    // Backend StatusBadge "error" (health.isError) — Backend Card로 scope.
    const backendCard = page.getByTestId("service-backend");
    await expect(backendCard.getByText("오류", { exact: true })).toBeVisible();
    // version 200 → admin/map 배지는 여전히 렌더.
    await expect(backendCard.getByText("admin 1.2.3")).toBeVisible();
    await expect(backendCard.getByText("map 2.0.0")).toBeVisible();

    // Dagster StatusBadge "error".
    const dagsterCard = page.getByTestId("service-dagster");
    await expect(dagsterCard.getByText("오류", { exact: true })).toBeVisible();

    // 최근 pipeline 실행: error.message <p>(text-destructive). 읽지 못한 것을 "없다"고 하지 않는다.
    const importCard = cards.filter({
      has: page.getByRole("heading", {
        name: "최근 파이프라인 실행",
        exact: true,
      }),
    });
    await expect(
      importCard.getByText(/\(HTTP 500\)/),
    ).toBeVisible();
    await expect(importCard.getByText("파이프라인 실행이 없습니다.")).toHaveCount(0);

    // Dedup pending 빈 상태.
    await expect(
      page.getByText("pending dedup review가 없습니다."),
    ).toBeVisible();

    // Dedup도 읽지 못했으면 빈 상태 대신 오류를 보인다.
    await routeDedup(page, (route) =>
      fulfillJson(route, { detail: "boom" }, 500),
    );
    await page.reload();
    await expect(page.getByText(/중복 후보를 불러오지 못했습니다/)).toBeVisible();
    await expect(page.getByText("pending dedup review가 없습니다.")).toHaveCount(0);
    await expect(
      page.getByRole("alert").getByText("중복 검수 대기", { exact: true }),
    ).toBeVisible();
  });

  test("metrics 로딩 → skeleton, resolve → metric 카드", async ({ page }) => {
    // metrics 라우트만 gate로 잡아 isLoading을 결정적으로 유지(임의 sleep 없음).
    let release: () => void = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });

    await routeHealth(page, (route) => fulfillJson(route, makeHealth()));
    await routeVersion(page, (route) => fulfillJson(route, makeVersion()));
    await routePipelineExecutions(page, (route) =>
      fulfillJson(route, makeImportExecutionsList([])),
    );
    await routeDedup(page, (route) => fulfillJson(route, makeDedupList([])));
    await routePipeline(page, (route) =>
      fulfillJson(route, makePipelineOverview()),
    );
    await routeMetrics(page, async (route) => {
      await gate;
      await fulfillJson(route, makeMetrics());
    });

    await page.goto("/");

    // metrics section: isLoading 동안 정확히 4개 MetricCardSkeleton.
    // pipeline executions 테이블은 즉시 resolve되므로 DataTable skeleton과
    // 충돌하지 않지만, data-testid="metric-skeleton"으로 metrics skeleton만 한정한다.
    const metricSkeletons = page.getByTestId("metric-skeleton");
    await expect(metricSkeletons).toHaveCount(4);
    // gate 동안 Features stat은 아직 없다(skeleton만 렌더).
    await expect(page.getByTestId("home-stat-features")).toHaveCount(0);

    release();

    await expect(page.getByTestId("home-stat-features")).toBeVisible();
    await expect(metricSkeletons).toHaveCount(0);
  });

  test("각 nav target 딥링크가 올바른 route+H1로 해석(full coverage)", async ({
    page,
  }) => {
    test.setTimeout(180_000);

    // 라이브/빈 backend를 직격하지만 각 목적지는 query 상태와 무관하게 shell+H1을
    // 렌더한다(home.spec docstring 회복력 계약). data 행이 아닌 URL+H1만 단언한다.
    // nav href 자체는 위 테스트가 전수 검증하므로 여기서는 direct deep-link로
    // 진입해 느린 live query와 click timing의 결합을 피한다.
    // H1이 admin-ops.spec에서 확인된 목적지만 H1 단언 — 나머지는 URL-only.
    const targetsWithH1: ReadonlyArray<{
      label: string;
      href: string;
      h1: string;
    }> = [
      {
        label: "Feature 목록",
        href: "/admin/features",
        h1: "Feature 목록",
      },
      { label: "이슈", href: "/admin/issues", h1: "이슈" },
      { label: "파이프라인", href: "/ops/pipeline", h1: "파이프라인" },
      { label: "데이터셋 신선도", href: "/ops/datasets", h1: "데이터셋 신선도" },
      { label: "정합성 점검", href: "/ops/consistency", h1: "정합성 점검" },
      { label: "로그·요청 타임라인", href: "/ops/logs", h1: "로그·요청 타임라인" },
      {
        label: "중복 검토",
        href: "/admin/features/dedup-reviews",
        h1: "중복 검토",
      },
      {
        label: "보강 검토",
        href: "/admin/features/enrichment-reviews",
        h1: "보강 검토",
      },
      {
        label: "POI 캐시 대상",
        href: "/admin/poi-cache-targets",
        h1: "POI 캐시 대상",
      },
      {
        label: "오프라인 업로드",
        href: "/admin/offline-uploads",
        h1: "오프라인 업로드",
      },
      { label: "백업", href: "/admin/backups", h1: "백업" },
    ];

    for (const { href, h1 } of targetsWithH1) {
      await page.goto(href, { waitUntil: "domcontentloaded" });
      await expect(page).toHaveURL(new RegExp(`${href}$`));
      await expect(
        page.getByRole("heading", { level: 1, name: h1 }),
      ).toBeVisible();
    }

    // H1 미검증 목적지 — URL만 단언(grounding 유지).
    const urlOnlyTargets: ReadonlyArray<{ href: string }> = [
      { href: "/features" },
      { href: "/admin/features/curated" },
    ];

    for (const { href } of urlOnlyTargets) {
      const urlPattern = new RegExp(`${href}$`);
      await page
        .goto(href, { timeout: 15_000, waitUntil: "commit" })
        .catch((error: unknown) => {
          if (!urlPattern.test(page.url())) {
            throw error;
          }
        });
      await expect(page).toHaveURL(urlPattern);
    }
  });
});
