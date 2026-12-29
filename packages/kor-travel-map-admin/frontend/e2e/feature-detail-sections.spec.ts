import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { CAPABILITIES, fullMenuAccess } from "./menu-access";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

/**
 * `/features/[featureId]` 상세 — 섹션 깊이 spec (T-AUDIT-0616 추가분).
 *
 * 기존 `feature-detail.spec.ts`가 커버하는 항목(기본 헤더+섹션 타이틀, raw_refs 1개,
 * nearby 1건, 404 alert)은 **재계획하지 않고**,
 * 행/셀/컬럼헤더/토글/에러 격리/요청 카운터 같은 **깊이**만 추가한다.
 *
 * 본 페이지는 admin 상세 라우트 + 공개 `GET /v1/features/nearby`를 쓴다.
 * 모든 mock body는 생성된 OpenAPI 스키마(`components["schemas"][...]`)에 바인딩해
 * 백엔드 DTO 변경 시 컴파일이 깨지도록 한다(admin-ops.spec 패턴).
 *
 * 라이브 실행 검증은 n150 Linux 환경에서 수행한다.
 */

type AdminFeatureDetailData = components["schemas"]["AdminFeatureDetailData"];
type AdminFeatureDetailFeatureRecord =
  components["schemas"]["AdminFeatureDetailFeatureRecord"];
type AdminFeatureDetailResponse =
  components["schemas"]["AdminFeatureDetailResponse"];
type AdminFeatureDetailSourceRecord =
  components["schemas"]["AdminFeatureDetailSourceRecord"];
type AdminFeatureDetailIssueRecord =
  components["schemas"]["AdminFeatureDetailIssueRecord"];
type AdminFeatureDetailOverrideRecord =
  components["schemas"]["AdminFeatureDetailOverrideRecord"];
type AdminFeatureDetailFileRecord =
  components["schemas"]["AdminFeatureDetailFileRecord"];
type CurationItemView = components["schemas"]["AdminCurationItemView"];
type FeaturesNearbyResponse = components["schemas"]["FeaturesNearbyResponse"];
type NearbyFeatureSummary = components["schemas"]["NearbyFeatureSummary"];

const FEATURE_ID = "f_1156010100_p_sectiondepth00001";
const DETAIL_PATH = `/v1/admin/features/${FEATURE_ID}`;
const NEARBY_PATH = "/v1/features/nearby";
const meta = { duration_ms: 1, request_id: "e2e-feature-detail-sections" };

// 식별 가능한 고정 값 — 셀/JSON 토글에서 그대로 찾을 수 있게 한다.
const SOURCE_PROVIDER = "python-visitkorea-api";
const ISSUE_VIOLATION_TYPE = "missing_address";
const OVERRIDE_FIELD_PATH = "name";
const FILE_OBJECT_KEY = "features/section-depth/image-001.jpg";
const RAW_DETAIL_MARKER = "e2e-detail-marker-value";
const RAW_REFS_MARKER = "e2e-raw-refs-marker-value";
const CURATION_COLLECTION_KEY = "tourism-100-2025-2026";
const CURATION_METADATA_MARKER = "e2e-curation-metadata-marker";

function makeFeature(
  overrides: Partial<AdminFeatureDetailFeatureRecord> = {},
): AdminFeatureDetailFeatureRecord {
  return {
    address: { road: "서울특별시 영등포구 여의공원로 120" },
    category: "01070300",
    created_at: "2026-06-01T00:00:00.000Z",
    detail: { place_kind: "park", marker: RAW_DETAIL_MARKER },
    feature_id: FEATURE_ID,
    kind: "place",
    lat: 37.5263,
    lon: 126.9239,
    marker_color: "P-01",
    marker_icon: "marker",
    name: "여의도공원",
    raw_refs: [],
    row_revision: 3,
    sido_code: "11",
    sigungu_code: "11560",
    lifecycle_state: "active",
    publication_state: "published",
    quality_state: "valid",
    updated_at: "2026-06-08T00:00:00.000Z",
    urls: { homepage: "https://example.test" },
    ...overrides,
  };
}

function makeSource(
  overrides: Partial<AdminFeatureDetailSourceRecord> = {},
): AdminFeatureDetailSourceRecord {
  return {
    confidence: 0.92,
    dataset_key: "visitkorea_area_based",
    expires_at: null,
    fetched_at: "2026-06-07T00:00:00.000Z",
    imported_at: "2026-06-07T01:00:00.000Z",
    observed_at: "2026-06-07T02:00:00.000Z",
    linked_at: "2026-06-07T01:30:00.000Z",
    match_method: "exact",
    provider: SOURCE_PROVIDER,
    raw_data: { contentid: "126508", title: "여의도공원" },
    raw_payload_hash: "hash-source-001",
    source_entity_id: "126508",
    source_entity_key: "se-e2e-visitkorea-126508",
    source_entity_type: "area_based_item",
    source_record_key: "python-visitkorea-api::visitkorea_area_based::126508",
    source_role: "primary",
    ...overrides,
  };
}

function makeCuration(
  overrides: Partial<CurationItemView> = {},
): CurationItemView {
  return {
    accepted_link_decision_id: "decision-section-depth-001",
    address: { road: "서울특별시 영등포구 여의공원로 120" },
    address_hint: "서울 영등포구",
    archived_at: null,
    collection_id: "collection-section-depth-001",
    collection_key: CURATION_COLLECTION_KEY,
    command_etag: '"1"',
    created_at: "2026-06-08T00:00:00.000Z",
    created_by: "e2e-admin",
    curation_item_id: "curation-item-section-depth-001",
    curation_relation: "primary_stop",
    current_import_row_id: "import-row-section-depth-001",
    dataset_key: "tourism-100",
    edition_key: "2025-2026",
    external_item_id: "tourism-100-yeouido",
    external_component_id: "primary",
    feature_category: "01070300",
    feature_id: FEATURE_ID,
    feature_kind: "place",
    feature_name: "여의도공원",
    item_summary: "2025~2026 선정지",
    item_title: "여의도공원",
    lat: 37.5263,
    link_actor: "e2e-admin",
    link_decided_at: "2026-06-08T00:00:00.000Z",
    link_evidence: { source: "e2e-explicit" },
    link_match_basis: "csv_explicit_feature_id",
    link_resolver_version: "curation-link-v1",
    lon: 126.9239,
    metadata: { marker: CURATION_METADATA_MARKER },
    place_name: "여의도공원",
    provider: "mcst",
    provider_dataset_id: 701,
    reuse_policy: "manual_review",
    row_revision: "1",
    sort_order: 12,
    source_name: "문화체육관광부",
    source_present: true,
    source_record_key: "mcst::tourism-100::yeouido",
    source_url: "https://example.test/tourism-100",
    status: "included",
    theme_group: "관광 선정",
    theme_name: "한국관광 100선",
    theme_slug: "korean-tourism-100",
    title: "2025~2026 한국관광 100선",
    updated_at: "2026-06-09T00:00:00.000Z",
    updated_by: "e2e-admin",
    ...overrides,
  };
}

function makeIssue(
  overrides: Partial<AdminFeatureDetailIssueRecord> = {},
): AdminFeatureDetailIssueRecord {
  return {
    dataset_key: "visitkorea_area_based",
    detected_at: "2026-06-08T02:00:00.000Z",
    issue_id: "issue-section-depth-001",
    message: "주소가 비어있습니다.",
    payload: {},
    provider: SOURCE_PROVIDER,
    resolved_at: null,
    severity: "warning",
    source_record_key: "python-visitkorea-api::visitkorea_area_based::126508",
    status: "open",
    violation_type: ISSUE_VIOLATION_TYPE,
    ...overrides,
  };
}

function makeOverride(
  overrides: Partial<AdminFeatureDetailOverrideRecord> = {},
): AdminFeatureDetailOverrideRecord {
  return {
    created_at: "2026-06-08T03:00:00.000Z",
    created_by: "local-admin",
    field_path: OVERRIDE_FIELD_PATH,
    override_id: "override-section-depth-001",
    override_value: "여의도 한강공원",
    prevent_provider_reactivation: false,
    reason: "운영자 이름 교정",
    source_record_key: "python-visitkorea-api::visitkorea_area_based::126508",
    source_value: "여의도공원",
    status: "active",
    ...overrides,
  };
}

function makeFile(
  overrides: Partial<AdminFeatureDetailFileRecord> = {},
): AdminFeatureDetailFileRecord {
  return {
    alt_text: "여의도공원 전경",
    bucket: "kor-travel-map",
    byte_size: 204_800,
    checksum_sha256: null,
    content_type: "image/jpeg",
    created_at: "2026-06-08T04:00:00.000Z",
    dataset_key: "visitkorea_area_based",
    display_order: 0,
    file_id: "file-section-depth-001",
    file_type: "image",
    height: 1080,
    object_key: FILE_OBJECT_KEY,
    payload: {},
    provider: SOURCE_PROVIDER,
    public_url: null,
    role: "primary_image",
    source_record_key: "python-visitkorea-api::visitkorea_area_based::126508",
    source_url: null,
    storage_backend: "rustfs",
    updated_at: "2026-06-08T04:00:00.000Z",
    width: 1920,
    ...overrides,
  };
}

function makeNearby(
  overrides: Partial<NearbyFeatureSummary> = {},
): NearbyFeatureSummary {
  return {
    category: "01070300",
    distance_m: 152.4,
    feature_id: "f_1156010100_p_neighbor00000001",
    kind: "place",
    lat: 37.527,
    lon: 126.924,
    name: "인근 카페",
    ...overrides,
  };
}

function makeDetailData(
  partial: Partial<AdminFeatureDetailData> = {},
): AdminFeatureDetailData {
  return {
    curations: [],
    feature: makeFeature(),
    files: [],
    issues: [],
    overrides: [],
    sources: [],
    state_transitions: [],
    ...partial,
  };
}

function makeDetailResponse(
  data: AdminFeatureDetailData,
): AdminFeatureDetailResponse {
  return { data, meta };
}

function makeNearbyResponse(
  items: NearbyFeatureSummary[],
): FeaturesNearbyResponse {
  return {
    data: {
      items,
      origin: { lat: 37.5263, lon: 126.9239, radius_m: 3000 },
    },
    meta,
  };
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function apiPath(url: URL): string {
  return url.pathname.startsWith("/api/proxy/")
    ? url.pathname.slice("/api/proxy".length)
    : url.pathname;
}

interface MockOptions {
  data?: AdminFeatureDetailData;
  nearby?: NearbyFeatureSummary[];
  nearbyStatus?: number;
}

interface MockCounters {
  detail: number;
  nearby: number;
  revision: number;
  /** admin 상세 라우트로 들어온 정확한 pathname 목록(deeplink 검증용). */
  detailPaths: string[];
}

async function mockFeatureDetail(
  page: Page,
  options: MockOptions = {},
): Promise<MockCounters> {
  const data = options.data ?? makeDetailData();
  const nearby = options.nearby ?? [];
  const counters: MockCounters = {
    detail: 0,
    nearby: 0,
    revision: 0,
    detailPaths: [],
  };

  await page.route("**/v1/admin/features/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const pathname = apiPath(url);
    // `/revision` — FeatureStatePanel의 `useAdminFeatureCorrectionBasis`가 마운트와 함께
    // 부르는 write 선행조건(ETag + row_revision). mock이 이걸 비워 두면 요청이 route를
    // 빠져나가 BFF/실백엔드로 향하고(= mock suite의 hermetic 계약 위반), 실패 응답이
    // "상태 명령을 적용하지 못했습니다" alert로 화면에 feature_id를 한 번 더 찍는다.
    // detail 본문의 `row_revision`을 그대로 echo해 basis가 1회 시도로 합의되게 한다.
    if (request.method() === "GET" && pathname.endsWith("/revision")) {
      counters.revision += 1;
      await route.fulfill({
        body: JSON.stringify({
          data: {
            feature_id: data.feature.feature_id,
            row_revision: data.feature.row_revision,
          },
        }),
        contentType: "application/json",
        // `fetchAdminFeatureCorrectionBasis`는 ETag가 없으면 즉시 throw한다.
        headers: { etag: `"${String(data.feature.row_revision)}"` },
        status: 200,
      });
      return;
    }
    if (request.method() === "GET" && pathname === DETAIL_PATH + "/state/transitions") {
      await fulfillJson(route, {
        data: { items: data.state_transitions },
        meta,
      } satisfies components["schemas"]["AdminFeatureStateTransitionsResponse"]);
      return;
    }
    if (request.method() === "GET" && pathname === DETAIL_PATH) {
      counters.detail += 1;
      counters.detailPaths.push(pathname);
      await fulfillJson(route, makeDetailResponse(data));
      return;
    }
    await route.continue();
  });

  await page.route("**/v1/features/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const pathname = apiPath(url);
    if (request.method() === "GET" && pathname === NEARBY_PATH) {
      counters.nearby += 1;
      if (options.nearbyStatus && options.nearbyStatus >= 400) {
        await fulfillJson(
          route,
          { detail: "nearby 조회 실패" },
          options.nearbyStatus,
        );
        return;
      }
      await fulfillJson(route, makeNearbyResponse(nearby));
      return;
    }
    await route.continue();
  });

  return counters;
}

test.describe("/features/[featureId] 섹션 깊이", () => {
  test("섹션 전체 깊이 — Sources/Issues/Overrides/Files 행 + 컬럼헤더 + 카운트", async ({
    page,
  }) => {
    await mockFeatureDetail(page, {
      data: makeDetailData({
        sources: [makeSource()],
        curations: [makeCuration()],
        issues: [makeIssue()],
        overrides: [makeOverride()],
        files: [makeFile()],
      }),
    });
    await page.goto(`/features/${FEATURE_ID}`);
    // 여러 장소를 탭으로 열어도 구분되게, 화면이 준비된 뒤에도 탭 제목에 ID가 남는다.
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Feature 관리 - Feature 상세");
    await expect(page).toHaveTitle(`Feature 관리 - Feature 상세 ${FEATURE_ID}`);

    const detailView = page.getByTestId("feature-detail-view");
    await expect(detailView).toBeVisible();

    const sectionScope = (title: string) =>
      detailView.locator("section").filter({ hasText: title }).first();

    // 섹션 타이틀 — detail-view scope 안에서만(헤더 nav 동명 링크와 분리).
    for (const section of [
      "출처",
      "큐레이션",
      "이슈",
      "보정값",
      "파일",
    ]) {
      await expect(sectionScope(section)).toBeVisible();
    }

    // 컬럼헤더는 소유 섹션 scope 안에서 검증한다. "provider"는 Sources/Files 두
    // 테이블이 모두 가지므로 detail-view 전체 scope에서는 strict-mode 충돌(2건)이
    // 난다 → 각 헤더를 자기 Section(<section> ancestor)으로 좁힌다(Nearby 카운트
    // 배지 검증과 동일한 house 패턴).
    // [헤더 텍스트, 소유 섹션 타이틀] — 섹션별 unique 헤더로 표가 렌더됐음을 확인.
    const sectionColumns: [string, string][] = [
      ["제공자", "출처"],
      ["원천 항목", "출처"],
      ["확인", "출처"],
      ["상세", "큐레이션"],
      ["필드", "보정값"],
      ["제공자", "파일"],
      ["객체", "파일"],
    ];
    for (const [column, section] of sectionColumns) {
      await expect(
        sectionScope(section).getByRole("columnheader", {
          name: column,
          exact: true,
        }),
      ).toBeVisible();
    }
    // Issues type 컬럼 헤더(violation_type가 아니라 헤더 텍스트 "유형").
    await expect(
      sectionScope("이슈").getByRole("columnheader", {
        name: "유형",
        exact: true,
      }),
    ).toBeVisible();

    // 채운 행의 식별 셀 값.
    await expect(detailView.getByText(SOURCE_PROVIDER).first()).toBeVisible();
    await expect(detailView.getByText(ISSUE_VIOLATION_TYPE)).toBeVisible();
    await expect(
      detailView.getByText(OVERRIDE_FIELD_PATH, { exact: true }).first(),
    ).toBeVisible();
    await expect(detailView.getByText(FILE_OBJECT_KEY)).toBeVisible();
    await expect(
      detailView.getByText("2025~2026 한국관광 100선", { exact: true }),
    ).toBeVisible();

    const curationSection = sectionScope("큐레이션");
    await curationSection.getByText("전체 정보").click();
    await expect(
      curationSection.getByText(new RegExp(CURATION_COLLECTION_KEY)),
    ).toBeVisible();
    await expect(
      curationSection.getByText(new RegExp(CURATION_METADATA_MARKER)),
    ).toBeVisible();
    await expect(
      curationSection.getByText("manual_review", { exact: true }),
    ).toBeVisible();

    const sourcesSection = sectionScope("출처");
    await sourcesSection.locator("summary").first().click();
    await expect(
      sourcesSection.getByText(new RegExp("hash-source-001")),
    ).toBeVisible();

    // 모든 표가 비어있지 않으므로 EMPTY_MESSAGE는 0건.
    await expect(detailView.getByText("데이터가 없습니다.")).toHaveCount(0);
  });

  test("100건에서 잘린 이슈·파일은 전체 수가 아니라 처음 100건이라고 보인다", async ({ page }) => {
    await mockFeatureDetail(page, {
      data: makeDetailData({
        issues: Array.from({ length: 100 }, (_, index) => makeIssue({ issue_id: `issue-${index}` })),
        overrides: [makeOverride()],
        files: Array.from({ length: 100 }, (_, index) => makeFile({ file_id: `file-${index}` })),
      }),
    });
    await page.goto(`/features/${FEATURE_ID}`);
    const detailView = page.getByTestId("feature-detail-view");
    await expect(detailView.getByLabel("이슈 처음 100건", { exact: true })).toBeVisible();
    await expect(detailView.getByLabel("파일 처음 100건", { exact: true })).toBeVisible();
    await expect(detailView.getByLabel("보정값 1건", { exact: true })).toBeVisible();
  });

  test("Nearby — self 제외 + distance 라벨 km/m 포맷 + 카운트 배지", async ({
    page,
  }) => {
    const neighbors: NearbyFeatureSummary[] = [
      // self — feature_id == FEATURE_ID 이므로 필터되어 렌더 안 됨.
      makeNearby({
        distance_m: 0,
        feature_id: FEATURE_ID,
        name: "여의도공원(자기 자신)",
      }),
      // distance_m >= 1000 → "x.xx km".
      makeNearby({
        distance_m: 1234.5,
        feature_id: "f_1156010100_p_neighbor00000002",
        name: "먼 전망대",
      }),
      // distance_m < 1000 → "NNN m".
      makeNearby({
        distance_m: 152.4,
        feature_id: "f_1156010100_p_neighbor00000003",
        name: "가까운 카페",
      }),
    ];
    await mockFeatureDetail(page, { nearby: neighbors });
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(page.getByText("주변", { exact: true })).toBeVisible();
    await expect(
      page.getByRole("columnheader", { name: "거리" }),
    ).toBeVisible();

    // self는 link로 렌더되지 않는다.
    await expect(
      page.getByRole("link", { name: /여의도공원\(자기 자신\)/ }),
    ).toHaveCount(0);

    // 두 이웃은 /features/{encoded id} href link로 렌더.
    const farLink = page.getByRole("link", { name: /먼 전망대/ });
    const nearLink = page.getByRole("link", { name: /가까운 카페/ });
    await expect(farLink).toBeVisible();
    await expect(nearLink).toBeVisible();
    await expect(farLink).toHaveAttribute(
      "href",
      "/features/f_1156010100_p_neighbor00000002",
    );

    // distance 포맷: 1234.5m → "1.23 km", 152.4m → "152 m".
    await expect(page.getByText("1.23 km")).toBeVisible();
    await expect(page.getByText("152 m")).toBeVisible();

    // Nearby 카운트 배지 = self 제외 후 항목 수(2).
    await expect(
      page
        .getByTestId("feature-detail-view")
        .getByText("주변", { exact: true })
        .locator("xpath=ancestor::section[1]")
        .getByText("2", { exact: true }),
    ).toBeVisible();
  });

  test("Nearby 호출 실패 — 패널 내부 alert + 페이지 잔존", async ({ page }) => {
    await mockFeatureDetail(page, { nearbyStatus: 500 });
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(page.getByText("주변", { exact: true })).toBeVisible();
    await expect(page.getByText("주변 장소를 불러오지 못했습니다")).toBeVisible();
    await expect(page.getByTestId("feature-detail-view")).toBeVisible();
  });

  test("좌표 없는 feature — Nearby '좌표가 없습니다' + nearby GET 미발생", async ({
    page,
  }) => {
    const counters = await mockFeatureDetail(page, {
      data: makeDetailData({ feature: makeFeature({ lat: null, lon: null }) }),
    });
    await page.goto(`/features/${FEATURE_ID}`);

    // Nearby 패널 자리표시.
    await expect(page.getByText("좌표가 없습니다.")).toBeVisible();
    // 헤더 coord dd가 "-"(coordLabel null → "-").
    await expect(page.getByText("좌표", { exact: true })).toBeVisible();

    // 상세 GET은 발생했으나(페이지 렌더 + 상태 basis 짝 맞추기 = 2회, 아래 deeplink
    // 테스트 주석 참조), nearby는 enabled=false라 0회.
    await expect.poll(() => counters.detail).toBe(2);
    await expect.poll(() => counters.nearby).toBe(0);
  });

  test("Raw 네이티브 <details> 토글 — detail open + raw_refs 토글로 JSON 노출", async ({
    page,
  }) => {
    await mockFeatureDetail(page, {
      data: makeDetailData({
        feature: makeFeature({
          detail: { marker: RAW_DETAIL_MARKER },
          raw_refs: [{ ref: RAW_REFS_MARKER }],
        }),
      }),
    });
    await page.goto(`/features/${FEATURE_ID}`);

    const detailView = page.getByTestId("feature-detail-view");

    // 4개 disclosure summary 텍스트.
    for (const summary of ["상세", "raw_refs", "urls", "주소"]) {
      await expect(
        detailView.locator("summary").getByText(summary, { exact: true }),
      ).toBeVisible();
    }

    // detail disclosure는 <details open> — 기본으로 JSON(<pre>) 값이 보인다.
    await expect(
      detailView.getByText(new RegExp(RAW_DETAIL_MARKER)),
    ).toBeVisible();

    // raw_refs는 닫혀 있어 처음엔 값이 숨겨져 있고, summary click 후 보인다.
    const rawRefsValue = detailView.getByText(new RegExp(RAW_REFS_MARKER));
    await expect(rawRefsValue).toBeHidden();
    await detailView.getByText("raw_refs", { exact: true }).click();
    await expect(rawRefsValue).toBeVisible();
  });

  test("feature_id deeplink — admin 상세 GET이 정확한 path로 1회 발사", async ({
    page,
  }) => {
    const counters = await mockFeatureDetail(page);
    await page.goto(`/features/${FEATURE_ID}`);

    const detailView = page.getByTestId("feature-detail-view");
    await expect(detailView).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "여의도공원" }),
    ).toBeVisible();
    // 헤더에 feature_id 원문(font-mono)이 그대로 보인다.
    await expect(detailView.getByText(FEATURE_ID)).toBeVisible();
    await expect(page.getByRole("link", { name: "수정" })).toHaveAttribute(
      "href",
      `/admin/features?feature_id=${encodeURIComponent(FEATURE_ID)}`,
    );

    // GET /v1/admin/features/{FEATURE_ID}는 그 path로만 들어온다(deeplink 인코딩 회귀 방지).
    // 횟수는 2회다: ① 읽기용 `useAdminFeatureDetail`, ② 쓰기 선행조건
    // `fetchAdminFeatureCorrectionBasis`가 revision(ETag)과 같은 시점의 상세를 다시 읽어
    // 짝을 맞추는 호출(src/api/features.ts). 예전 단언(1회)은 mock이 `/revision`을 비워 둬
    // 그 호출이 첫 단계에서 실패하는 동안만 참이었다 — 실제 백엔드에서는 늘 2회였다.
    await expect.poll(() => counters.detail).toBe(2);
    expect(counters.revision).toBe(1);
    expect(new Set(counters.detailPaths)).toEqual(new Set([DETAIL_PATH]));
  });
});

test.describe("상세 화면의 상태 명령과 복구", () => {
  const path = "/features/" + FEATURE_ID;
  const apply = (page: Page) => page.getByRole("button", { name: "공개·품질 적용" });
  const retire = (page: Page) => page.getByRole("button", { name: "종료", exact: true });

  test.beforeEach(async ({ page }) => {
    await installInertOpsLiveWebSocket(page, { mockCapabilities: true });
    await page.route(CAPABILITIES, fullMenuAccess);
  });

  test("품질만 격리하면 공개 상태는 보내지 않고 갱신한 상세를 새 기준으로 삼는다", async ({ page }) => {
    const data = makeDetailData();
    await mockFeatureDetail(page, { data });
    await page.route("**" + DETAIL_PATH + "/state", async (route) => {
      const req = route.request();
      expect(req.method()).toBe("PATCH");
      expect(req.headers()["if-match"]).toBe('"3"');
      expect(req.headers()["idempotency-key"]).toBeTruthy();
      expect(req.postDataJSON()).toEqual({
        action: "patch", quality_state: "quarantined", reason_code: "review_pending",
      });
      data.feature.quality_state = "quarantined";
      data.feature.row_revision++;
      await fulfillJson(route, {
        data: {
          feature_id: FEATURE_ID, audit_transition_id: 1, row_revision: 4,
          lifecycle_state: "active", publication_state: "published", quality_state: "quarantined",
        },
        meta,
      } satisfies components["schemas"]["AdminFeatureStateResponse"]);
    });
    await page.goto(path);
    const quality = page.getByLabel("품질 상태 변경");
    await expect(quality).toHaveValue("valid");
    await expect(apply(page)).toBeDisabled();
    await quality.selectOption("quarantined");
    await page.getByLabel("상태 변경 사유 코드").fill("  review_pending  ");
    await apply(page).click();
    await expect(page.getByText("공개 또는 품질 상태를 바꾸면 적용할 수 있습니다", { exact: true }).first()).toBeVisible();
    await expect(quality).toHaveValue("quarantined");
    await expect(page.getByLabel("공개 상태 변경")).toHaveValue("published");
    await expect(apply(page)).toBeDisabled();
  });

  test("공개 변경 권한을 거절하면 사유를 남기고 사용자가 기존 상태로 돌아갈 수 있다", async ({ page }) => {
    await mockFeatureDetail(page);
    await page.route("**" + DETAIL_PATH + "/state", (route) =>
      fulfillJson(route, { status: 403, request_id: "state-denied" }, 403),
    );
    await page.goto(path);
    const publication = page.getByLabel("공개 상태 변경");
    await publication.selectOption("draft");
    await page.getByLabel("상태 변경 사유 코드").fill("inspect");
    await apply(page).click();
    const alert = page.getByRole("alert").filter({ hasText: "상태 명령을 적용하지 못했습니다" });
    await expect(alert).toContainText("state-denied");
    await expect(page.getByLabel("상태 변경 사유 코드")).toHaveValue("inspect");
    await expect(publication).toHaveValue("draft");
    await publication.selectOption("published");
    await expect(apply(page)).toBeDisabled();
  });

  test("종료 확인을 취소하면 공개 상태와 편집 가능한 원본이 유지된다", async ({ page }) => {
    await mockFeatureDetail(page);
    await page.route("**" + DETAIL_PATH + "/state", () => {
      throw new Error("종료를 취소한 뒤 상태 쓰기가 발생했습니다");
    });
    await page.goto(path);
    await retire(page).click();
    const dialog = page.getByRole("alertdialog");
    await expect(dialog).toContainText("비공개로 잠깁니다");
    await dialog.getByRole("button", { name: "취소" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(retire(page)).toBeEnabled();
    await expect(page.getByLabel("공개 상태 변경")).toHaveValue("published");
    await expect(page.getByRole("button", { name: "현재 source로 재활성화" })).toHaveCount(0);
  });

  test("종료된 장소는 비공개만 허용하고 유효한 source로 재활성화해야 종료 잠금이 풀린다", async ({ page }) => {
    const data = makeDetailData({
      feature: makeFeature({ lifecycle_state: "retired", publication_state: "suppressed" }),
    });
    await mockFeatureDetail(page, { data });
    await page.route("**" + DETAIL_PATH + "/state/reactivate", async (route) => {
      const req = route.request();
      expect(req.method()).toBe("POST");
      expect(req.headers()["if-match"]).toBe('"3"');
      expect(req.headers()["idempotency-key"]).toMatch(/\S/);
      expect(req.postDataJSON()).toEqual({
        provider_dataset_id: 703, source_entity_key: "entity", source_record_key: "record",
        reason_code: "admin_ui_reactivate",
      });
      data.feature.lifecycle_state = "active";
      data.feature.row_revision++;
      await fulfillJson(route, {
        data: {
          feature_id: FEATURE_ID, audit_transition_id: 2, row_revision: 4,
          lifecycle_state: "active", publication_state: "suppressed", quality_state: "valid",
        },
        meta,
      } satisfies components["schemas"]["AdminFeatureStateResponse"]);
    });
    await page.goto(path);
    await expect(retire(page)).toBeDisabled();
    const publication = page.getByLabel("공개 상태 변경");
    await expect(publication.locator("option")).toHaveCount(1);
    await expect(publication).toHaveValue("suppressed");
    const restore = page.getByRole("button", { name: "현재 source로 재활성화" });
    const dataset = page.getByLabel("재활성 provider dataset ID");
    await dataset.fill("1.5");
    await page.getByLabel("재활성 source entity key").fill(" entity ");
    await page.getByLabel("재활성 source record key").fill(" record ");
    await expect(restore).toBeDisabled();
    await dataset.fill("703");
    await page.getByLabel("상태 변경 사유 코드").fill("");
    await restore.click();
    await expect(restore).toHaveCount(0);
    await expect(retire(page)).toBeEnabled();
    await expect(publication.locator('option[value="published"]')).toHaveCount(1);
  });

  test("기준 ETag 누락 시 상세는 읽되 변경 명령을 전송하지 않는다", async ({ page }) => {
    await mockFeatureDetail(page);
    await page.route("**" + DETAIL_PATH + "/revision", (route) =>
      fulfillJson(route, { data: { feature_id: FEATURE_ID, row_revision: 3 }, meta }),
    );
    await page.route("**" + DETAIL_PATH + "/state", () => {
      throw new Error("ETag 없는 쓰기가 발생했습니다");
    });
    await page.goto(path);
    const alert = page.getByRole("alert").filter({ hasText: "상태 명령을 적용하지 못했습니다" });
    await expect(alert).toContainText("ETag");
    await page.getByLabel("공개 상태 변경").selectOption("draft");
    await apply(page).click();
    await expect(alert).toBeVisible();
    await expect(page.getByRole("heading", { name: "여의도공원" })).toBeVisible();
  });

  test("감사 이력만 재시도하면 미적용 품질 선택은 유지되고 빈 이력 안내로 바뀐다", async ({ page }) => {
    await mockFeatureDetail(page);
    const pattern = "**" + DETAIL_PATH + "/state/transitions**";
    await page.route(pattern, (route) => fulfillJson(route, { detail: "이력 조회 중단" }, 503));
    await page.goto(path);
    const alert = page.getByRole("alert").filter({ hasText: "상태 감사 이력을 불러오지 못했습니다" });
    await expect(alert).toBeVisible();
    await page.getByLabel("품질 상태 변경").selectOption("quarantined");
    await page.unroute(pattern);
    await alert.getByRole("button", { name: "다시 시도" }).click();
    await expect(page.getByText("상태 전이 이력이 없습니다.")).toBeVisible();
    await expect(alert).toHaveCount(0);
    await expect(page.getByLabel("품질 상태 변경")).toHaveValue("quarantined");
    await expect(apply(page)).toBeEnabled();
  });
});
