// T-VN-H06: dedup 목록이 OFFSET→keyset cursor로 전환됨에 따라 이 spec을 cursor 계약으로
// 재작성했다 — mock은 `cursor` 쿼리로 slice하고 `next_cursor`를 돌려주며, 페이지네이션
// 단언은 실제 CursorPager 라벨(첫 페이지/다음)과 요약(`page N · 총 X건 · 이 페이지 Y개`)을
// 쓴다. 런타임 검증은 Windows Playwright에서 대기(n150 Linux 게이트·GitHub CI 머지
// 게이트 밖) — type-check는 통과.
import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

// 손으로 쓴 record shape 대신 **생성된 OpenAPI 스키마**에 바인딩한다(#308 리뷰).
// 백엔드 DTO가 바뀌면 mock factory가 타입 불일치로 컴파일 실패 → mock-실계약 drift 감지.
type DedupFeatureRecord = components["schemas"]["DedupFeatureRecord"];
type DedupReviewRecord = components["schemas"]["DedupReviewRecord"];
type DedupReviewListResponse = components["schemas"]["DedupReviewListResponse"];
type DedupReviewListMeta = DedupReviewListResponse["meta"];
type DedupReviewDetailResponse =
  components["schemas"]["DedupReviewDetailResponse"];
type DedupReviewDecisionRequest =
  components["schemas"]["DedupReviewDecisionRequest"];
type DedupReviewDecisionResponse =
  components["schemas"]["DedupReviewDecisionResponse"];
type DedupReviewDecisionData = components["schemas"]["DedupReviewDecisionData"];
type ReviewFeatureDetailRecord =
  components["schemas"]["ReviewFeatureDetailRecord"];
type ReviewSourceDetailRecord =
  components["schemas"]["ReviewSourceDetailRecord"];

const MOCK_NOW = "2026-06-08T00:00:00.000Z";

// 행 accessible name(셀 텍스트 concat)에서 strict-mode 충돌을 피하려고 구분되는 이름을 쓴다.
const REVIEW_ID_1 = "dedup-review-0001-aaaa-bbbb-cccc-000000000001";
const REVIEW_ID_2 = "dedup-review-0002-aaaa-bbbb-cccc-000000000002";
const FEATURE_A_ID = "python-mois-api::mois_license::DEDUP_A_alpha";
const FEATURE_B_ID = "python-visitkorea-api::vk_place::DEDUP_B_beta";

function apiPathname(url: URL): string {
  return url.pathname.replace(/^\/api\/proxy/, "");
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function makeDedupFeature(
  overrides: Partial<DedupFeatureRecord> = {},
): DedupFeatureRecord {
  return {
    category: "02020101",
    dataset_key: "mois_license",
    feature_id: FEATURE_A_ID,
    kind: "place",
    lat: null,
    lon: null,
    name: "DEDUP_A_alpha",
    provider: "python-mois-api",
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
    distance_m: 12.5,
    feature_a: makeDedupFeature(),
    // feature_b에 좌표를 줘서 master 버튼 라벨이 'B: {name} · 좌표✓'가 되게 한다.
    feature_b: makeDedupFeature({
      category: "02020101",
      dataset_key: "vk_place",
      feature_id: FEATURE_B_ID,
      lat: 37.5665,
      lon: 126.978,
      name: "DEDUP_B_beta",
      provider: "python-visitkorea-api",
    }),
    name_score: 0.92,
    review_id: REVIEW_ID_1,
    reviewed_at: null,
    reviewed_by: null,
    spatial_score: 0.88,
    status: "pending",
    total_score: 2.8,
    ...overrides,
  };
}

function listResponse(
  items: DedupReviewRecord[],
  options: {
    pageSize?: number;
    total?: number;
    nextCursor?: string | null;
  } = {},
): DedupReviewListResponse {
  const meta: DedupReviewListMeta = {
    duration_ms: 1,
    page: {
      next_cursor: options.nextCursor ?? null,
      page_size: options.pageSize ?? 100,
      total: options.total ?? items.length,
    },
    request_id: "e2e-dedup-list",
  };
  return {
    data: { items },
    meta,
  };
}

function decisionResponse(
  review: DedupReviewRecord,
  body: DedupReviewDecisionRequest,
): DedupReviewDecisionResponse {
  const data: DedupReviewDecisionData = {
    changed: true,
    decision: body.decision,
    loser_feature_id:
      body.decision === "merged"
        ? body.master_feature_id === review.feature_b.feature_id
          ? review.feature_a.feature_id
          : review.feature_b.feature_id
        : null,
    master_feature_id:
      body.decision === "merged"
        ? (body.master_feature_id ?? review.feature_a.feature_id)
        : null,
    merge_id: body.decision === "merged" ? "merge-0001" : null,
    review_id: review.review_id,
    source_links_dropped: 0,
    source_links_moved: body.decision === "merged" ? 1 : null,
  };
  return {
    data,
    meta: { duration_ms: 1, request_id: "e2e-dedup-decision" },
  };
}

function makeReviewSource(
  feature: DedupFeatureRecord,
): ReviewSourceDetailRecord {
  return {
    confidence: 100,
    dataset_key: feature.dataset_key ?? "dataset",
    fetched_at: MOCK_NOW,
    imported_at: MOCK_NOW,
    linked_at: MOCK_NOW,
    match_method: "natural_key",
    provider: feature.provider ?? "provider",
    raw_data: {
      address: `${feature.name} address`,
      name: feature.name,
      phone: "02-0000-0000",
    },
    raw_payload_hash: `${feature.feature_id}-hash`,
    source_entity_id: `${feature.feature_id}-entity`,
    source_entity_type: feature.kind,
    source_record_key: `${feature.feature_id}-source`,
    source_role: "primary",
    observed_at: MOCK_NOW,
  };
}

function makeReviewFeatureDetail(
  feature: DedupFeatureRecord,
): ReviewFeatureDetailRecord {
  return {
    address: { label: `${feature.name} address` },
    category: feature.category,
    created_at: MOCK_NOW,
    detail: {
      memo: `${feature.name} detail`,
      phone: "02-0000-0000",
    },
    feature_id: feature.feature_id,
    kind: feature.kind,
    lat: feature.lat,
    lon: feature.lon,
    marker_color: null,
    marker_icon: null,
    name: feature.name,
    raw_refs: [],
    sources: [makeReviewSource(feature)],
    lifecycle_state: "active",
    publication_state: "published",
    quality_state: "valid",
    updated_at: MOCK_NOW,
    urls: { homepage: "https://example.invalid" },
  };
}

function detailResponse(review: DedupReviewRecord): DedupReviewDetailResponse {
  return {
    data: {
      category_score: review.category_score,
      created_at: review.created_at,
      decision_reason: review.decision_reason,
      distance_m: review.distance_m,
      feature_a: makeReviewFeatureDetail(review.feature_a),
      feature_b: makeReviewFeatureDetail(review.feature_b),
      name_score: review.name_score,
      review_id: review.review_id,
      reviewed_at: review.reviewed_at,
      reviewed_by: review.reviewed_by,
      scored_at: review.scored_at,
      eligibility: review.eligibility,
      match_rule: review.eligibility === null ? null : "score_or_same_name",
      max_distance_m: review.eligibility === null ? null : 300,
      peak_total_score: review.eligibility === null ? null : 99.9,
      peak_scored_at: review.eligibility === null ? null : review.scored_at,
      spatial_score: review.spatial_score,
      status: review.status,
      total_score: review.total_score,
    },
    meta: { duration_ms: 1, request_id: "e2e-dedup-detail" },
  };
}

// PATCH decision → review.status로 매핑 (refetch가 '완료' 상태를 반영하도록).
const DECISION_TO_STATUS: Record<
  DedupReviewDecisionRequest["decision"],
  string
> = {
  accepted: "accepted",
  rejected: "rejected",
  merged: "merged",
  ignored: "ignored",
};

interface DedupMockHandle {
  requests: {
    list: number;
    patch: number;
    bodies: DedupReviewDecisionRequest[];
    paths: string[];
    lastListUrl: URL | null;
    listUrls: URL[];
  };
  /** mutex 시나리오용 — PATCH 라우트를 직접 열어둘 때 호출해 보류 중인 응답을 풀어준다. */
  releasePatch: () => void;
}

/**
 * 상태있는(stateful) dedup 목록/결정 mock. PATCH가 in-memory record의 status를
 * 바꾸므로 invalidateQueries(['dedup-reviews']) 후 refetch가 '완료' 상태를 반영한다
 * (admin-ops storeChange 패턴). `/v1/admin/features/dedup-reviews`만 가로채 Next.js 문서/RSC
 * 네비게이션('/admin/features/dedup-reviews')은 건드리지 않는다.
 */
async function mockDedupReviews(
  page: Page,
  options: {
    /** status별 행 집합. status absent/'pending' 기본 행을 'pending' 키로 둔다. */
    byStatus?: Record<string, DedupReviewRecord[]>;
    /** PATCH 응답을 수동 해제할 때까지 보류(mutex 시나리오). */
    holdPatch?: boolean;
  } = {},
): Promise<DedupMockHandle> {
  const handle: DedupMockHandle = {
    requests: {
      list: 0,
      patch: 0,
      bodies: [],
      paths: [],
      lastListUrl: null,
      listUrls: [],
    },
    releasePatch: () => {},
  };

  // review_id → 현재 status (PATCH로 변형). 기본 pending 행들을 시드한다.
  const pending = options.byStatus?.pending ?? [makeDedupReview()];
  const statusById = new Map<string, string>();
  for (const review of pending) statusById.set(review.review_id, review.status);

  function rowsForStatus(status: string | null): DedupReviewRecord[] {
    // 'all'(=status param 없음) 또는 'pending'이면 기본 pending 행 집합을 status로 덧씌워 반환.
    if (options.byStatus && status && options.byStatus[status]) {
      return options.byStatus[status];
    }
    const base = pending.map((review) => ({
      ...review,
      status: statusById.get(review.review_id) ?? review.status,
    }));
    if (!status) return base; // 'all' 센티넬: status param 없음
    return base.filter((review) => review.status === status);
  }

  function filteredRows(url: URL): DedupReviewRecord[] {
    const statuses = url.searchParams.getAll("status");
    const status = statuses.length > 0 ? statuses[0] : null;
    const q = url.searchParams.get("q")?.toLowerCase();
    const providers = url.searchParams.getAll("provider");
    const datasets = url.searchParams.getAll("dataset_key");
    const kinds = url.searchParams.getAll("kind");
    const categories = url.searchParams.getAll("category");
    // 재채점 판정 필터(2026-11-30) — 서버처럼 `unjudged`가 판정 안 한 행(null)을 고른다.
    const eligibilities = url.searchParams.getAll("eligibility");
    const minScore = Number(url.searchParams.get("min_score") ?? Number.NaN);
    const maxScore = Number(url.searchParams.get("max_score") ?? Number.NaN);
    return rowsForStatus(status).filter((review) => {
      const features = [review.feature_a, review.feature_b];
      const text = [
        review.review_id,
        ...features.flatMap((feature) => [feature.feature_id, feature.name]),
      ]
        .join(" ")
        .toLowerCase();
      return (
        (!q || text.includes(q)) &&
        (providers.length === 0 ||
          features.some((feature) =>
            providers.includes(feature.provider ?? ""),
          )) &&
        (datasets.length === 0 ||
          features.some((feature) =>
            datasets.includes(feature.dataset_key ?? ""),
          )) &&
        (kinds.length === 0 ||
          features.some((feature) => kinds.includes(feature.kind))) &&
        (categories.length === 0 ||
          features.some((feature) => categories.includes(feature.category))) &&
        (eligibilities.length === 0 ||
          eligibilities.includes(review.eligibility ?? "unjudged")) &&
        (Number.isNaN(minScore) || review.total_score >= minScore) &&
        (Number.isNaN(maxScore) || review.total_score <= maxScore)
      );
    });
  }

  await page.route("**/v1/admin/features/dedup-reviews**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = apiPathname(url);

    if (
      request.method() === "GET" &&
      path === "/v1/admin/features/dedup-reviews"
    ) {
      handle.requests.list += 1;
      handle.requests.lastListUrl = url;
      handle.requests.listUrls.push(url);
      const pageSize = Number(url.searchParams.get("page_size") ?? 100);
      const rows = filteredRows(url);
      // keyset cursor 목록: cursor는 offset을 인코딩(첫 페이지=cursor 없음),
      // next_cursor는 다음 시작 offset(끝이면 null). 실제 서버 계약과 동형.
      const cursorParam = url.searchParams.get("cursor");
      const start = cursorParam === null ? 0 : Math.max(0, Number(cursorParam));
      const nextStart = start + pageSize;
      const nextCursor = nextStart < rows.length ? String(nextStart) : null;
      await fulfillJson(
        route,
        listResponse(rows.slice(start, start + pageSize), {
          nextCursor,
          pageSize,
          total: rows.length,
        }),
      );
      return;
    }

    if (
      request.method() === "GET" &&
      path.startsWith("/v1/admin/features/dedup-reviews/")
    ) {
      const reviewId = decodeURIComponent(
        path.slice("/v1/admin/features/dedup-reviews/".length),
      );
      const review =
        pending.find((item) => item.review_id === reviewId) ??
        makeDedupReview({ review_id: reviewId });
      await fulfillJson(route, detailResponse(review));
      return;
    }

    if (
      request.method() === "PATCH" &&
      path.startsWith("/v1/admin/features/dedup-reviews/")
    ) {
      handle.requests.patch += 1;
      const body = request.postDataJSON() as DedupReviewDecisionRequest;
      handle.requests.bodies.push(body);
      const reviewId = decodeURIComponent(
        path.slice("/v1/admin/features/dedup-reviews/".length),
      );
      handle.requests.paths.push(reviewId);
      const review =
        pending.find((item) => item.review_id === reviewId) ??
        makeDedupReview({ review_id: reviewId });

      const respond = async () => {
        statusById.set(reviewId, DECISION_TO_STATUS[body.decision]);
        await fulfillJson(route, decisionResponse(review, body));
      };

      if (options.holdPatch) {
        // mutex 시나리오: 수동 해제까지 decision.isPending을 유지한다.
        await new Promise<void>((resolve) => {
          handle.releasePatch = () => resolve();
        });
      }
      await respond();
      return;
    }

    throw new Error(
      `Unhandled dedup-reviews route: ${request.method()} ${url}`,
    );
  });

  return handle;
}

/**
 * /admin/features/dedup-reviews 액션 depth (admin-ops smoke 위 추가분).
 * accept/reject/ignore/merge(수동·자동)·취소·mutex·status filter·empty·error·bulk.
 */
test.describe("admin/dedup-reviews actions", () => {
  // 병합 단추는 관리자에게만 보인다.
  test.beforeEach(({ page }) => installInertOpsLiveWebSocket(page));

  test("row click opens detail compare dialog with map and raw fields", async ({
    page,
  }) => {
    const review = makeDedupReview({
      feature_a: makeDedupFeature({
        lat: 37.5664,
        lon: 126.9781,
        name: "DEDUP_A_detail",
      }),
      feature_b: makeDedupFeature({
        lat: 37.5665,
        lon: 126.978,
        name: "DEDUP_B_detail",
        provider: "python-visitkorea-api",
      }),
      review_id: "dedup-review-detail-aaaa-bbbb-cccc-000000000020",
    });
    await mockDedupReviews(page, { byStatus: { pending: [review] } });

    await page.goto("/admin/features/dedup-reviews");
    const row = page.getByRole("row", { name: /DEDUP_A_detail/ });
    await expect(row).toBeVisible();

    await row.click();

    const dialog = page.getByRole("dialog", { name: "중복 상세 비교" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByText("후보 A")).toBeVisible();
    await expect(dialog.getByText("후보 B")).toBeVisible();
    // 닫기는 제목과 같은 줄의 오른쪽에 있다. 아래로 내려가면 빈 줄이 하나 더 생긴다.
    const title = await dialog.getByRole("heading", { name: "중복 상세 비교" }).boundingBox();
    const close = await dialog.getByRole("button", { name: "닫기", exact: true }).boundingBox();
    const frame = await dialog.boundingBox();
    expect(close!.y).toBeLessThan(title!.y + title!.height);
    expect(close!.x).toBeGreaterThan(frame!.x + frame!.width / 2);
    await expect(dialog).toContainText("DEDUP_A_detail detail");
    await expect(dialog).toContainText("DEDUP_B_detail detail");
    await expect(page.getByTestId("dedup-detail-map")).toBeVisible();
    // 두 후보의 마커는 색으로 구분된다.
    const [colorA, colorB] = await Promise.all(
      ["A: DEDUP_A_detail", "B: DEDUP_B_detail"].map((name) =>
        dialog
          .getByTitle(`Feature ${name}`)
          .evaluate((element) => getComputedStyle(element).backgroundColor),
      ),
    );
    expect(colorA).not.toBe(colorB);
  });

  test("중복 표시한 행은 합치지 않은 채 남고 이어서 병합할 수 있다", async ({
    page,
  }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    await expect(
      page.getByRole("heading", { level: 1, name: "중복 검토" }),
    ).toBeVisible();

    await expect(
      page.getByRole("row", { name: /DEDUP_A_alpha/ }),
    ).toBeVisible();

    // 기본 목록 쿼리: page_size=100, 첫 페이지라 page·cursor 모두 없음, status='pending'.
    const firstList = handle.requests.lastListUrl;
    expect(firstList?.searchParams.get("page_size")).toBe("100");
    expect(firstList?.searchParams.has("page")).toBe(false);
    expect(firstList?.searchParams.has("cursor")).toBe(false);
    expect(firstList?.searchParams.getAll("status")).toEqual(["pending"]);

    // 결정 후 refetch에서도 행이 유지되도록 status 필터를 'all'로 바꾼다(enrichment-reviews
    // 패턴) — 기본 'pending' 필터면 accepted record가 목록에서 빠진다.
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");

    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "중복 표시" }).click();

    await expect.poll(() => handle.requests.patch).toBe(1);
    expect(handle.requests.paths[0]).toBe(REVIEW_ID_1);
    expect(handle.requests.bodies[0]).toMatchObject({
      decision: "accepted",
      decision_reason: "admin-ui accepted",
    });
    expect(handle.requests.bodies[0]).not.toHaveProperty("reviewed_by");

    // refetch가 status='accepted'를 반영한다. 다시 판정할 수는 없고 병합만 남는다.
    for (const name of ["중복 표시", "거절", "무시"])
      await expect(row.getByRole("button", { name })).toHaveCount(0);
    await expect(row.getByText("중복 표시")).toBeVisible();
    await row.getByRole("button", { name: "병합" }).click();
    await row.getByRole("button", { name: /^B:/ }).click();
    await expect.poll(() => handle.requests.patch).toBe(2);
    expect(handle.requests.bodies[1]).toMatchObject({
      decision: "merged",
      master_feature_id: FEATURE_B_ID,
    });
    await expect(row.getByText("완료")).toBeVisible();
  });

  test("reject decision PATCHes decision=rejected without master_feature_id", async ({
    page,
  }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    // 결정 후 refetch에서도 행이 유지되도록 'all'로 전환(기본 'pending' 필터면 rejected
    // record가 목록에서 빠져 '완료'를 못 본다).
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");
    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "거절" }).click();

    await expect.poll(() => handle.requests.patch).toBe(1);
    expect(handle.requests.bodies[0]).toMatchObject({
      decision: "rejected",
      decision_reason: "admin-ui rejected",
    });
    expect(handle.requests.bodies[0]).not.toHaveProperty("reviewed_by");
    // reject 본문에는 master_feature_id 키가 없다(merge만 전송).
    expect(handle.requests.bodies[0].master_feature_id).toBeUndefined();

    // status-filter의 'rejected' option 텍스트와 충돌하지 않도록 행 범위로 '완료'만 단언.
    await expect(row.getByText("완료")).toBeVisible();
  });

  test("ignore decision PATCHes decision=ignored", async ({ page }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "무시" }).click();

    await expect.poll(() => handle.requests.patch).toBe(1);
    expect(handle.requests.bodies[0]).toMatchObject({
      decision: "ignored",
      decision_reason: "admin-ui ignored",
    });
    expect(handle.requests.bodies[0]).not.toHaveProperty("reviewed_by");
  });

  test("merge with explicit master (B) sends master_feature_id=feature_b", async ({
    page,
  }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    // 병합 후 refetch에서도 행이 유지되도록 'all'로 전환(기본 'pending' 필터면 merged
    // record가 목록에서 빠져 '완료'를 못 본다).
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");
    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "병합" }).click();

    // inline master 선택 패널(mergeKey === review_id 분기)이 뜨고 bare accept/reject는 사라진다.
    await expect(
      row.getByText("남길 장소 선택 (나머지는 이 장소로 합칩니다)"),
    ).toBeVisible();
    await expect(row.getByRole("button", { name: "중복 표시" })).toHaveCount(0);
    // feature_b는 좌표 보유 → 'B: DEDUP_B_beta · 좌표✓'; /^B:/로 좌표✓ suffix에 견고하게 매칭.
    await expect(row.getByRole("button", { name: /^B:/ })).toBeVisible();
    await expect(row.getByRole("button", { name: /^A:/ })).toBeVisible();

    await row.getByRole("button", { name: /^B:/ }).click();

    await expect.poll(() => handle.requests.patch).toBe(1);
    expect(handle.requests.bodies[0]).toMatchObject({
      decision: "merged",
      master_feature_id: FEATURE_B_ID,
      decision_reason: "admin-ui merge (master 수동 선택)",
    });
    expect(handle.requests.bodies[0]).not.toHaveProperty("reviewed_by");

    // onSettled → setMergeKey(null), refetch는 status='merged' → '완료', 패널 사라짐.
    await expect(row.getByText("완료")).toBeVisible();
    await expect(
      page.getByText("남길 장소 선택 (나머지는 이 장소로 합칩니다)"),
    ).toHaveCount(0);
  });

  test("merge with automatic master (자동 선정) omits master_feature_id", async ({
    page,
  }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "병합" }).click();
    await row.getByRole("button", { name: "자동 선정" }).click();

    await expect.poll(() => handle.requests.patch).toBe(1);
    expect(handle.requests.bodies[0]).toMatchObject({
      decision: "merged",
      decision_reason: "admin-ui merge (master 자동 선정)",
    });
    expect(handle.requests.bodies[0]).not.toHaveProperty("reviewed_by");
    // 자동 경로는 masterFeatureId === undefined → JSON.stringify가 키를 drop.
    expect(handle.requests.bodies[0].master_feature_id).toBeUndefined();
  });

  test("merge 취소 closes the master panel without a mutation", async ({
    page,
  }) => {
    // PATCH 라우트를 등록하지 않는다 — '취소'가 decision.mutate를 호출하면 mock이 throw하며 fail.
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row).toBeVisible();

    await row.getByRole("button", { name: "병합" }).click();
    await expect(
      row.getByText("남길 장소 선택 (나머지는 이 장소로 합칩니다)"),
    ).toBeVisible();

    await row.getByRole("button", { name: "취소" }).click();

    // 패널이 닫히고 기본 actions 분기(bare 'accept')로 복귀.
    await expect(
      page.getByText("남길 장소 선택 (나머지는 이 장소로 합칩니다)"),
    ).toHaveCount(0);
    await expect(row.getByRole("button", { name: "중복 표시" })).toBeVisible();
    expect(handle.requests.patch).toBe(0);
  });

  test("ADR-039 mutex — while a decision is pending every action button is disabled", async ({
    page,
  }) => {
    // 두 pending 행 시드. PATCH를 열어둔 채(holdPatch) decision.isPending=true를 유지해
    // disabled={decision.isPending} 가드(서버측 dedup-merge advisory lock의 client 반영)를 관찰.
    const reviewA = makeDedupReview();
    const reviewB = makeDedupReview({
      feature_a: makeDedupFeature({
        feature_id: "python-mois-api::mois_license::DEDUP_A_gamma",
        name: "DEDUP_A_gamma",
      }),
      feature_b: makeDedupFeature({
        feature_id: "python-visitkorea-api::vk_place::DEDUP_B_delta",
        lat: 37.5,
        lon: 127.0,
        name: "DEDUP_B_delta",
        provider: "python-visitkorea-api",
      }),
      review_id: REVIEW_ID_2,
    });
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: [reviewA, reviewB] },
      holdPatch: true,
    });

    await page.goto("/admin/features/dedup-reviews");
    // 병합 settle 후 refetch에서도 row1이 유지되도록 'all'로 전환(기본 'pending' 필터면
    // merged record가 목록에서 빠져 '완료'를 못 본다). 'all'은 byStatus.pending 행 집합을
    // status param 없이 그대로 반환한다(rowsForStatus(null) → base).
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");
    const row1 = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    const row2 = page.getByRole("row", { name: /DEDUP_A_gamma/ });
    await expect(row1).toBeVisible();
    await expect(row2).toBeVisible();

    // row1 master 패널 열고 '자동 선정'으로 in-flight mutation 시작.
    await row1.getByRole("button", { name: "병합" }).click();
    await row1.getByRole("button", { name: "자동 선정" }).click();

    // pending 동안 다른 행의 accept 버튼이 disabled.
    await expect(row2.getByRole("button", { name: "중복 표시" })).toBeDisabled();
    await expect(row2.getByRole("button", { name: "거절" })).toBeDisabled();

    // 보류된 PATCH 해제 → 정확히 1회, refetch 후 row1은 '완료'로 collapse.
    handle.releasePatch();
    await expect.poll(() => handle.requests.patch).toBe(1);
    await expect(row1.getByText("완료")).toBeVisible();
    await expect(row2.getByRole("button", { name: "중복 표시" })).toBeEnabled();
  });

  // 2026-11-30 dedup 큐 재채점 — refresh가 다시 내보내지 않은 pending 쌍은 닫지 않고 다시 매긴다.
  // 관리자는 목록에서 후보 규칙 미달·dedup 대상 아님을 구분해야 한다(적격·미판정 행에는 배지를
  // 달지 않고, 매일 같은 날짜인 채점 시각은 상세에만 둔다).
  test("eligibility badges mark below-threshold and inactive rows, not eligible ones", async ({
    page,
  }) => {
    const scoredAt = "2026-11-30T09:05:00.000Z";
    const eligible = makeDedupReview({
      eligibility: "eligible",
      feature_a: makeDedupFeature({ name: "ELIG_eligible" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000031",
      scored_at: scoredAt,
      total_score: 79.96,
    });
    const below = makeDedupReview({
      decision_reason: "manual_review",
      eligibility: "below_threshold",
      feature_a: makeDedupFeature({ name: "ELIG_below" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000032",
      scored_at: scoredAt,
      total_score: 45,
    });
    const inactive = makeDedupReview({
      eligibility: "feature_ineligible",
      feature_a: makeDedupFeature({ name: "ELIG_inactive" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000033",
      scored_at: scoredAt,
      total_score: 70,
    });
    const unscored = makeDedupReview({
      eligibility: null,
      feature_a: makeDedupFeature({ name: "ELIG_unscored" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000034",
      scored_at: null,
      total_score: 60,
    });
    const autoBand = makeDedupReview({
      eligibility: "auto_merge_band_excluded",
      feature_a: makeDedupFeature({ name: "ELIG_autoband" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000035",
      scored_at: scoredAt,
      total_score: 92,
    });
    await mockDedupReviews(page, {
      byStatus: { pending: [eligible, below, inactive, unscored, autoBand] },
    });

    await page.goto("/admin/features/dedup-reviews");
    const belowRow = page.getByRole("row", { name: /ELIG_below/ });
    const inactiveRow = page.getByRole("row", { name: /ELIG_inactive/ });
    const eligibleRow = page.getByRole("row", { name: /ELIG_eligible/ });
    const unscoredRow = page.getByRole("row", { name: /ELIG_unscored/ });
    await expect(belowRow).toBeVisible();

    await expect(
      belowRow.locator('[data-eligibility="below_threshold"]'),
    ).toHaveText("후보 규칙 미달");
    await expect(
      inactiveRow.locator('[data-eligibility="feature_ineligible"]'),
    ).toHaveText("dedup 대상 아님");
    // 자동 병합 점수대는 미달과 다른 배지다 — 강한 중복을 거절로 오도하지 않는다(#1591 N3).
    await expect(
      page
        .getByRole("row", { name: /ELIG_autoband/ })
        .locator('[data-eligibility="auto_merge_band_excluded"]'),
    ).toHaveText("자동 병합 점수대");
    // 적격은 소음이라 목록에 배지를 달지 않는다 — 후보 규칙 미달이 묻히지 않게.
    await expect(eligibleRow.locator("[data-eligibility]")).toHaveCount(0);
    await expect(unscoredRow.locator("[data-eligibility]")).toHaveCount(0);
    // 채점 시각은 목록 어느 행에도 없다(상세에만).
    for (const row of [belowRow, inactiveRow, eligibleRow, unscoredRow]) {
      await expect(row).not.toContainText("채점");
    }
  });

  test("eligibility filter sends the eligibility param; 전체 omits it", async ({
    page,
  }) => {
    const eligible = makeDedupReview({
      eligibility: "eligible",
      feature_a: makeDedupFeature({ name: "FILTER_eligible" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000041",
      scored_at: MOCK_NOW,
    });
    const below = makeDedupReview({
      eligibility: "below_threshold",
      feature_a: makeDedupFeature({ name: "FILTER_below" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000042",
      scored_at: MOCK_NOW,
    });
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: [eligible, below] },
    });

    await page.goto("/admin/features/dedup-reviews");
    await expect(page.getByRole("row", { name: /FILTER_eligible/ })).toBeVisible();
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.has("eligibility"))
      .toBe(false);

    // 접근 가능한 이름이 보이는 라벨과 같다(WCAG 2.5.3 label-in-name).
    const filter = page.getByLabel("채점 판정", { exact: true });
    // 옵션은 raw enum이 아니라 한글 라벨이다(design.md §Copy).
    await expect(filter.locator("option")).toHaveText([
      "전체",
      "후보 규칙 미달",
      "자동 병합 점수대",
      "dedup 대상 아님",
      "적격",
      "미판정",
    ]);
    await filter.selectOption("below_threshold");
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.getAll("eligibility"))
      .toEqual(["below_threshold"]);
    await expect(page.getByRole("row", { name: /FILTER_below/ })).toBeVisible();
    await expect(page.getByRole("row", { name: /FILTER_eligible/ })).toHaveCount(0);

    // 전체로 돌아가면 첫 조회와 같은 query key라 그 캐시(eligibility param 없는 요청)를 다시 쓴다 —
    // 새 요청이 나가지 않으므로 마지막 URL이 아니라 화면과 첫 요청으로 확인한다.
    await filter.selectOption("all");
    await expect(page.getByRole("row", { name: /FILTER_eligible/ })).toBeVisible();
    await expect(page.getByRole("row", { name: /FILTER_below/ })).toBeVisible();
    expect(handle.requests.listUrls[0]?.searchParams.has("eligibility")).toBe(false);
    expect(
      handle.requests.listUrls.filter((url) => url.searchParams.has("eligibility")).map(
        (url) => url.searchParams.getAll("eligibility"),
      ),
    ).toEqual([["below_threshold"]]);
  });

  test("eligibility filter 미판정 sends unjudged and lists only null rows", async ({
    page,
  }) => {
    const judged = makeDedupReview({
      eligibility: "eligible",
      feature_a: makeDedupFeature({ name: "UNJ_judged" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000061",
      scored_at: MOCK_NOW,
    });
    const unjudged = makeDedupReview({
      eligibility: null,
      feature_a: makeDedupFeature({ name: "UNJ_null" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000062",
      scored_at: null,
    });
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: [judged, unjudged] },
    });

    await page.goto("/admin/features/dedup-reviews");
    await expect(page.getByRole("row", { name: /UNJ_judged/ })).toBeVisible();
    await page.getByLabel("채점 판정", { exact: true }).selectOption("unjudged");
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.getAll("eligibility"))
      .toEqual(["unjudged"]);
    await expect(page.getByRole("row", { name: /UNJ_null/ })).toBeVisible();
    await expect(page.getByRole("row", { name: /UNJ_judged/ })).toHaveCount(0);
  });

  test("detail dialog shows the scored time and current eligibility", async ({
    page,
  }) => {
    const review = makeDedupReview({
      eligibility: "below_threshold",
      feature_a: makeDedupFeature({ name: "ELIG_detail" }),
      review_id: "dedup-review-elig-aaaa-bbbb-cccc-000000000051",
      scored_at: "2026-11-30T09:05:00.000Z",
      total_score: 45,
    });
    await mockDedupReviews(page, { byStatus: { pending: [review] } });

    await page.goto("/admin/features/dedup-reviews");
    await page.getByRole("row", { name: /ELIG_detail/ }).click();

    const dialog = page.getByRole("dialog", { name: "중복 상세 비교" });
    await expect(dialog).toBeVisible();
    const scores = dialog.getByLabel("중복 점수", { exact: true });
    await expect(scores).toContainText("마지막 채점 시각");
    await expect(scores).toContainText("마지막 채점 판정");
    await expect(
      scores.locator('[data-eligibility="below_threshold"]'),
    ).toHaveText("후보 규칙 미달");
    // 진입 규칙(반경 포함)과 회귀 흔적(pending 동안의 최고 점수)도 상세에서 본다.
    await expect(scores).toContainText("점수 또는 같은 이름 · 반경 300.0m");
    await expect(scores).toContainText("최고 점수");
    await expect(scores).toContainText("99.9");
  });

  test("status filter sends the selected status param; 'all' omits it", async ({
    page,
  }) => {
    const mergedReview = makeDedupReview({
      feature_a: makeDedupFeature({
        feature_id: "python-mois-api::mois_license::DEDUP_A_merged",
        name: "DEDUP_A_merged",
      }),
      review_id: "dedup-review-0003-merged-0000-0000-000000000003",
      status: "merged",
    });
    const handle = await mockDedupReviews(page, {
      byStatus: {
        pending: [makeDedupReview()],
        merged: [mergedReview],
      },
    });

    await page.goto("/admin/features/dedup-reviews");
    await expect(
      page.getByRole("row", { name: /DEDUP_A_alpha/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("columnheader", { name: "후보 A" }),
    ).toBeVisible();

    // 'merged' 선택 → queryKey 변경 → 마지막 GET의 status=['merged'].
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("merged");
    await expect(page.getByText("DEDUP_A_merged")).toBeVisible();
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.getAll("status"))
      .toEqual(["merged"]);

    // 'all' → status: undefined → 마지막 GET에 status param 없음(센티넬은 param 미전송).
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");
    await expect(
      page.getByRole("row", { name: /DEDUP_A_alpha/ }),
    ).toBeVisible();
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.has("status"))
      .toBe(false);
  });

  test("search and dedup-specific filters are sent as GET params", async ({
    page,
  }) => {
    const filterReview = makeDedupReview({
      total_score: 95,
      feature_a: makeDedupFeature({
        category: "02020101",
        dataset_key: "mois_license",
        feature_id: "python-mois-api::mois_license::DEDUP_A_filter",
        kind: "place",
        name: "DEDUP_A_filter",
        provider: "python-mois-api",
      }),
      review_id: "dedup-review-filter-aaaa-bbbb-cccc-000000000010",
    });
    const otherReview = makeDedupReview({
      total_score: 40,
      feature_a: makeDedupFeature({
        category: "01010100",
        dataset_key: "vk_event",
        feature_id: "python-visitkorea-api::vk_event::DEDUP_A_other",
        kind: "event",
        name: "DEDUP_A_other",
        provider: "python-visitkorea-api",
      }),
      review_id: "dedup-review-filter-aaaa-bbbb-cccc-000000000011",
    });
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: [filterReview, otherReview] },
    });

    await page.goto("/admin/features/dedup-reviews");
    await page.getByRole("textbox", { name: "검색", exact: true }).fill("filter");
    await page.getByRole("combobox", { name: "종류", exact: true }).selectOption("place");
    await page.getByLabel("제공자", { exact: true }).fill("python-mois-api");
    await page.getByLabel("제공자", { exact: true }).press("Enter");
    await page.getByLabel("데이터셋", { exact: true }).fill("mois_license");
    await page.getByLabel("데이터셋", { exact: true }).press("Enter");
    await page.getByLabel("카테고리", { exact: true }).fill("02020101");
    await page.getByLabel("카테고리", { exact: true }).press("Enter");
    await page.getByRole("combobox", { name: "점수", exact: true }).selectOption("high");
    await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption("25");

    await expect(
      page.getByRole("row", { name: /DEDUP_A_filter/ }),
    ).toBeVisible();
    await expect(page.getByRole("row", { name: /DEDUP_A_other/ })).toHaveCount(
      0,
    );

    await expect
      .poll(() => {
        const params = handle.requests.lastListUrl?.searchParams;
        return params
          ? {
              category: params.getAll("category"),
              datasetKey: params.getAll("dataset_key"),
              kind: params.getAll("kind"),
              minScore: params.get("min_score"),
              pageSize: params.get("page_size"),
              provider: params.getAll("provider"),
              q: params.get("q"),
            }
          : null;
      })
      .toEqual({
        category: ["02020101"],
        datasetKey: ["mois_license"],
        kind: ["place"],
        minScore: "90",
        pageSize: "25",
        provider: ["python-mois-api"],
        q: "filter",
      });
  });

  test("page-size select drives cursor pagination controls", async ({
    page,
  }) => {
    const rows = Array.from({ length: 26 }, (_value, index) =>
      makeDedupReview({
        feature_a: makeDedupFeature({
          feature_id: `python-mois-api::mois_license::DEDUP_A_page_${index}`,
          name: `DEDUP_A_page_${index}`,
        }),
        review_id: `dedup-review-page-${String(index).padStart(4, "0")}-aaaa-bbbb-cccc`,
      }),
    );
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: rows },
    });

    await page.goto("/admin/features/dedup-reviews");
    await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption("25");

    // keyset CursorPager: 첫 페이지/다음만, 요약은 `page N · 총 X건 · 이 페이지 Y개`.
    await expect(
      page.getByText(/1쪽\s*·\s*총 26건\s*·\s*이 페이지 25개/),
    ).toHaveCount(2);
    await expect(page.getByLabel("dedup 첫 페이지")).toHaveCount(2);
    await expect(page.getByLabel("dedup 다음 페이지")).toHaveCount(2);
    await expect(page.getByLabel("dedup 첫 페이지").first()).toBeDisabled();
    await expect(page.getByLabel("dedup 다음 페이지").first()).toBeEnabled();

    await page.getByLabel("dedup 다음 페이지").first().click();
    await expect
      .poll(() => handle.requests.lastListUrl?.searchParams.get("cursor"))
      .toBe("25");
    await expect(
      page.getByText(/2쪽\s*·\s*총 26건\s*·\s*이 페이지 1개/),
    ).toHaveCount(2);
    await expect(
      page.getByRole("row", { name: /DEDUP_A_page_25/ }),
    ).toBeVisible();
    await expect(page.getByLabel("dedup 다음 페이지").first()).toBeDisabled();
    await expect(page.getByLabel("dedup 첫 페이지").first()).toBeEnabled();

    await page.getByLabel("dedup 첫 페이지").first().click();
    // 첫 페이지 복귀 시 client는 cursor를 비우지만(goFirstPage→setCursor(null)),
    // [cursor=null, pageSize=25] 조합은 초기 로드에서 이미 페치돼 React Query 캐시에서
    // 서빙되므로 새 HTTP 요청이 없다(lastListUrl는 page-2 cursor=25로 stale). 따라서
    // lastListUrl HTTP 단언 대신 렌더 상태(page-1 데이터·요약)로 복귀를 검증한다.
    await expect(
      page.getByText(/1쪽\s*·\s*총 26건\s*·\s*이 페이지 25개/),
    ).toHaveCount(2);
    await expect(
      page.getByRole("row", { name: /DEDUP_A_page_0(?!\d)/ }),
    ).toBeVisible();
    await expect(
      page.getByRole("row", { name: /DEDUP_A_page_25/ }),
    ).toHaveCount(0);
  });

  test("empty list renders the dedup empty message", async ({ page }) => {
    await mockDedupReviews(page, { byStatus: { pending: [] } });

    await page.goto("/admin/features/dedup-reviews");

    await expect(
      page.getByRole("heading", { level: 1, name: "중복 검토" }),
    ).toBeVisible();
    await expect(page.getByText("dedup review가 없습니다.")).toBeVisible();
    await expect(page.getByLabel("dedup 첫 페이지")).toHaveCount(2);
    await expect(page.getByLabel("dedup 다음 페이지")).toHaveCount(2);
    await expect(page.getByLabel("dedup 첫 페이지").first()).toBeDisabled();
    await expect(page.getByLabel("dedup 다음 페이지").first()).toBeDisabled();
    await expect(
      page.getByText(/1쪽\s*·\s*총 0건\s*·\s*이 페이지 0개/),
    ).toHaveCount(2);
    for (const column of ["리뷰", "점수", "후보 A", "후보 B", "작업"]) {
      await expect(
        page.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
  });

  test("list error renders the destructive alert (role=alert)", async ({
    page,
  }) => {
    await page.route("**/v1/admin/features/dedup-reviews**", async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = apiPathname(url);
      if (
        request.method() === "GET" &&
        path === "/v1/admin/features/dedup-reviews"
      ) {
        await route.fulfill({ status: 500, body: "" });
        return;
      }
      await route.continue();
    });

    await page.goto("/admin/features/dedup-reviews");

    // variant='destructive' Alert => role=alert (Wave-1 gotcha).
    await expect(
      page.getByRole("alert").filter({ hasText: "dedup review 처리 실패" }),
    ).toBeVisible();
    // AlertDescription = reviews.error.message; 전체 로컬라이즈 메시지 결합을 피해 부분 매칭.
    await expect(page.getByText(/오류가 발생했습니다\. \(HTTP 500\)/)).toBeVisible();
    // 읽지 못한 것을 "없다"고 하지 않는다.
    await expect(page.getByText("dedup review가 없습니다.")).toHaveCount(0);
    // 헤딩 + AdminShell 새로고침 버튼은 그대로 남는다.
    await expect(
      page.getByRole("heading", { level: 1, name: "중복 검토" }),
    ).toBeVisible();
    await expect(page.getByRole("button", { name: "새로고침" })).toBeVisible();
  });

  test("bulk accept on selected pending rows fires one PATCH per row", async ({
    page,
  }) => {
    const reviewA = makeDedupReview();
    const reviewB = makeDedupReview({
      feature_a: makeDedupFeature({
        feature_id: "python-mois-api::mois_license::DEDUP_A_gamma",
        name: "DEDUP_A_gamma",
      }),
      feature_b: makeDedupFeature({
        feature_id: "python-visitkorea-api::vk_place::DEDUP_B_delta",
        lat: 37.5,
        lon: 127.0,
        name: "DEDUP_B_delta",
        provider: "python-visitkorea-api",
      }),
      review_id: REVIEW_ID_2,
    });
    const handle = await mockDedupReviews(page, {
      byStatus: { pending: [reviewA, reviewB] },
    });

    await page.goto("/admin/features/dedup-reviews");

    // 행-준비 대기(Wave-1 early-click race guard): 첫 select 체크박스가 보일 때까지.
    const rowSelect = page.getByRole("checkbox", { name: "행 선택" });
    await expect(rowSelect.first()).toBeVisible();

    // 전체 선택: base-ui checkbox aria-checked가 신뢰 불가하므로 bulk toolbar 텍스트로 단언.
    await page.getByRole("checkbox", { name: "전체 선택" }).click();
    await expect(page.getByText("2개 선택됨")).toBeVisible();
    // 누르기 전에 합치지 않는다는 것과 되돌릴 수 없다는 것이 보인다.
    await expect(page.getByText(/장소를 합치지 않고/)).toBeVisible();
    await expect(page.getByText(/한 쌍씩 ‘병합’/)).toBeVisible();
    await expect(page.getByText(/판정은 되돌릴 수 없습니다/)).toBeVisible();

    await page.getByRole("button", { name: "선택 중복 표시" }).click();

    // decideBulk가 pending 행마다 decide(...,'accepted') → PATCH 2회.
    await expect.poll(() => handle.requests.patch).toBe(2);
    for (const body of handle.requests.bodies) {
      expect(body).toMatchObject({
        decision: "accepted",
        decision_reason: "admin-ui accepted",
      });
      expect(body).not.toHaveProperty("reviewed_by");
    }
    // invalidation refetch 후 setRowSelection({}) → toolbar 사라짐.
    await expect(page.getByText(/개 선택됨/)).toHaveCount(0);
  });

  // @kor-travel/ui 0.2.6(common #83): VirtualTable 선택 칸이 md(768px) 미만에서 44×44가 되어
  // 체크박스 터치 영역(max-md:after:-inset-[15px])과 칸이 일치한다. 넓은 화면은 마우스면 24px, 터치면 44px이다.
  for (const width of [390, 1440]) {
    test(`row select cell touch target @${width}px`, async ({ page, hasTouch }) => {
      await page.setViewportSize({ width, height: 900 });
      await mockDedupReviews(page, {
        byStatus: { pending: [makeDedupReview()] },
      });

      await page.goto("/admin/features/dedup-reviews");
      const box = page.getByRole("checkbox", { name: "행 선택" }).first();
      await expect(box).toBeVisible();
      // elementFromPoint는 viewport 밖이면 null — 칸의 가장자리까지 보이게 화면 가운데로 옮긴다.
      await box.evaluate((el) => el.scrollIntoView({ block: "center" }));

      const m = await box.evaluate((el) => {
        const cell = el.closest("td,[role=cell],[role=gridcell]");
        if (!(cell instanceof HTMLElement)) {
          throw new Error("row select checkbox has no enclosing cell");
        }
        const cr = cell.getBoundingClientRect();
        const br = el.getBoundingClientRect();
        const cx = br.left + br.width / 2;
        const cy = br.top + br.height / 2;
        const hit = (x: number, y: number) => {
          const t = document.elementFromPoint(x, y);
          return !!t && (t === el || el.contains(t));
        };
        return {
          cellH: cr.height,
          cellW: cr.width,
          cx,
          cy,
          hitDown21: hit(cx, cy + 21),
          hitLeft21: hit(cx - 21, cy),
          hitRight21: hit(cx + 21, cy),
          hitUp21: hit(cx, cy - 21),
          outsideRight: hit(cr.right + 1, cy),
        };
      });

      if (width < 768 || hasTouch) {
        expect(Math.round(m.cellW)).toBe(44);
        expect(Math.round(m.cellH)).toBeGreaterThanOrEqual(44);
        // 중심에서 상하좌우 21px(44px 칸의 가장자리 안쪽)이 모두 체크박스에 닿는다.
        expect(m.hitLeft21).toBe(true);
        expect(m.hitRight21).toBe(true);
        expect(m.hitUp21).toBe(true);
        expect(m.hitDown21).toBe(true);
        // 터치 영역이 옆 칸으로 새지 않는다(첫 열이라 왼쪽은 표 컨테이너가 자른다).
        expect(m.outsideRight).toBe(false);

        // 가장자리를 실제로 눌러도 행 상세가 아니라 선택이 된다.
        await page.mouse.click(m.cx - 21, m.cy);
        await expect(page.getByText("1개 선택됨")).toBeVisible();
        await expect(
          page.getByRole("dialog", { name: "중복 상세 비교" }),
        ).toHaveCount(0);
      } else {
        expect(Math.round(m.cellW)).toBe(24);
      }
    });
  }
});

test.describe("admin/dedup-reviews 운영자", () => {
  test.beforeEach(({ page }) =>
    installInertOpsLiveWebSocket(page, {
      identityRoles: ["viewer", "operator"],
    }),
  );

  test("관리자가 아니면 병합할 수 없고, 중복 표시한 행은 완료로 보인다", async ({
    page,
  }) => {
    const handle = await mockDedupReviews(page);

    await page.goto("/admin/features/dedup-reviews");
    const identity = page.getByTestId("map-admin-identity");
    await expect(identity).toContainText("운영자");
    await expect(identity).not.toContainText("관리자");
    await page.getByRole("combobox", { name: "상태", exact: true }).selectOption("all");

    const row = page.getByRole("row", { name: /DEDUP_A_alpha/ });
    await expect(row.getByRole("button", { name: "중복 표시" })).toBeVisible();
    await expect(page.getByRole("button", { name: "병합" })).toHaveCount(0);

    await row.getByRole("button", { name: "중복 표시" }).click();
    await expect.poll(() => handle.requests.patch).toBe(1);
    await expect(row.getByText("완료")).toBeVisible();
    await expect(row.getByRole("button", { name: "병합" })).toHaveCount(0);
  });
});
