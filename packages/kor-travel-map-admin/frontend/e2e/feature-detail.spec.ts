import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";

/**
 * `/features/[featureId]` 상세 — ZERO 커버 페이지 spec
 * (T-AUDIT-0616, `docs/reports/e2e-scenario-coverage-2026-06-16.md` §1.5).
 *
 * 본 페이지는 **admin 상세 라우트** `/v1/admin/features/{id}`를 쓴다(공개 라우트 아님).
 * 임의 featureId는 빈 DB에서 404이므로 admin 상세 + public nearby를 mock한다.
 * (감사 보고서의 "지도/AddressMatchReport/raw JSON 토글/재검증"은 실제 컴포넌트엔 없다 —
 * 실제 섹션은 Sources/Issues/Overrides/History/Files + Map/Nearby/Raw(<details>)다.)
 *
 * 라이브 실행 검증은 n150 Linux 환경에서 수행한다.
 */

type AdminFeatureDetailFeatureRecord =
  components["schemas"]["AdminFeatureDetailFeatureRecord"];
type AdminFeatureDetailResponse =
  components["schemas"]["AdminFeatureDetailResponse"];
type FeaturesNearbyResponse = components["schemas"]["FeaturesNearbyResponse"];
type NearbyFeatureSummary = components["schemas"]["NearbyFeatureSummary"];

const FEATURE_ID = "f_1156010100_p_e2eabc1234567890";
const DETAIL_PATH = `/v1/admin/features/${FEATURE_ID}`;
const meta = { duration_ms: 1, request_id: "e2e-feature-detail" };

function makeFeature(
  overrides: Partial<AdminFeatureDetailFeatureRecord> = {},
): AdminFeatureDetailFeatureRecord {
  return {
    address: { road: "서울특별시 영등포구 여의공원로 120" },
    category: "01070300",
    created_at: "2026-06-01T00:00:00.000Z",
    detail: { place_kind: "park" },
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

function makeDetailResponse(
  feature: AdminFeatureDetailFeatureRecord,
): AdminFeatureDetailResponse {
  return {
    data: {
      curations: [],
      feature,
      files: [],
      issues: [],
      overrides: [],
      sources: [],
      state_transitions: [],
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

async function mockFeatureDetail(
  page: Page,
  options: {
    feature?: AdminFeatureDetailFeatureRecord;
    nearby?: NearbyFeatureSummary[];
    detailStatus?: number;
  } = {},
) {
  const feature = options.feature ?? makeFeature();
  const nearby = options.nearby ?? [];

  await page.route("**/v1/admin/features/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (
      request.method() === "GET" &&
      (url.pathname === DETAIL_PATH ||
        url.pathname === `/api/proxy${DETAIL_PATH}`)
    ) {
      if (options.detailStatus && options.detailStatus >= 400) {
        await fulfillJson(
          route,
          { detail: "feature 없음" },
          options.detailStatus,
        );
        return;
      }
      await fulfillJson(route, makeDetailResponse(feature));
      return;
    }
    await route.continue();
  });

  await page.route("**/v1/features/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (
      url.pathname === "/v1/features/nearby" ||
      url.pathname === "/api/proxy/v1/features/nearby"
    ) {
      const body: FeaturesNearbyResponse = {
        data: {
          items: nearby,
          origin: { lat: 37.5263, lon: 126.9239, radius_m: 3000 },
        },
        meta,
      };
      await fulfillJson(route, body);
      return;
    }
    await route.continue();
  });
}

test.describe("/features/[featureId]", () => {
  test("상세 render — 헤더 + Sources/Issues/Overrides/History/Files + Raw", async ({
    page,
  }) => {
    await mockFeatureDetail(page);
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(page.getByTestId("feature-detail-view")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "여의도공원" }),
    ).toBeVisible();
    // 헤더 dl 라벨.
    await expect(page.getByText("coord", { exact: true })).toBeVisible();
    // 메인 섹션 타이틀(detail view scope — 헤더 nav의 동명 링크 'Issues'와 구분).
    const detailView = page.getByTestId("feature-detail-view");
    // T-VN-36: whole-row 변경 이력 패널("History")이 사라지고 notice 전용
    // "Notice History"만 남았다.
    for (const section of [
      "Sources",
      "Issues",
      "Overrides",
      "Files",
      "Map",
    ]) {
      await expect(
        detailView.getByText(section, { exact: true }),
      ).toBeVisible();
    }
    // Raw <details> disclosure.
    await expect(page.getByText("raw_refs", { exact: true })).toBeVisible();
  });

  test("nearby 항목 render", async ({ page }) => {
    await mockFeatureDetail(page, {
      nearby: [
        {
          category: "01070300",
          distance_m: 152.4,
          feature_id: "f_1156010100_p_neighbor00000001",
          kind: "place",
          lat: 37.527,
          lon: 126.924,
          name: "인근 카페",
        },
      ],
    });
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(page.getByText("Nearby", { exact: true })).toBeVisible();
    await expect(page.getByRole("link", { name: /인근 카페/ })).toBeVisible();
  });

  test("weather kind feature — weather 패널·weather API 호출 없이 일반 패널", async ({
    page,
  }) => {
    // Map은 weather 기능을 제공하지 않는다(owner 결정 2026-10-01). kind 정의는 남으므로
    // 옛 weather feature가 열려도 전용 패널 없이 일반 패널로 떨어져야 하고 `/weather`를
    // 부르지 않아야 한다.
    const weatherRequests: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.includes("/weather")) {
        weatherRequests.push(request.url());
      }
    });
    await mockFeatureDetail(page, {
      feature: makeFeature({ kind: "weather" }),
    });
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(
      page.getByText("kind 전용 상세 화면이 아직 없는 feature"),
    ).toBeVisible();
    await expect(page.getByTestId("feature-weather-panel")).toHaveCount(0);
    expect(weatherRequests).toEqual([]);
  });

  test("해양수산부 해수욕장(ADR-129) — 일반 패널 + raw detail에 visitor_info.beach 원문", async ({
    page,
  }) => {
    // admin 상세는 해수욕장 전용 패널이 없다(일반 패널) — 방문 안내는 raw `detail` JSON으로 본다.
    // 저장 모양(`facility_info.visitor_info`)을 재생성된 OpenAPI 스키마에 바인딩해, 계약에서
    // `beach`·`mof_beach`가 빠지면 tsc가 먼저 깨진다.
    const visitorInfo: components["schemas"]["PlaceVisitorInfo"] = {
      source: "mof_beach",
      attribution: "해양수산부",
      beach: {
        characteristics: "모래",
        width_m: 60,
        length_m: 1800,
        related_site_name: "솔향강릉",
        related_site_url: "http://www.gn.go.kr/tour/",
        emergency_contact: "강릉시보건소(033-660-7500)",
      },
      truncated_fields: [],
    };
    await mockFeatureDetail(page, {
      feature: makeFeature({
        category: "01050100",
        detail: {
          place_kind: "beach",
          facility_info: { beach_kind: "모래", visitor_info: visitorInfo },
        },
        lat: 37.8055,
        lon: 128.9077,
        marker_icon: "beach",
        marker_color: "P-07",
        name: "경포해수욕장",
        sido_code: "51",
        sigungu_code: "51150",
        urls: {},
      }),
    });
    await page.goto(`/features/${FEATURE_ID}`);

    const detailView = page.getByTestId("feature-detail-view");
    await expect(
      page.getByRole("heading", { name: "경포해수욕장" }),
    ).toBeVisible();
    await expect(
      page.getByText("kind 전용 상세 화면이 아직 없는 feature"),
    ).toBeVisible();
    // detail disclosure는 기본으로 열려 있다 — 해수욕장 묶음 원문이 그대로 보인다.
    await expect(detailView.getByText(/"mof_beach"/)).toBeVisible();
    await expect(detailView.getByText(/강릉시보건소\(033-660-7500\)/)).toBeVisible();
    await expect(detailView.getByText(/"width_m": 60/)).toBeVisible();
  });

  test("404 — feature 상세 조회 실패 alert", async ({ page }) => {
    await mockFeatureDetail(page, { detailStatus: 404 });
    await page.goto(`/features/${FEATURE_ID}`);

    await expect(page.getByText("feature 상세 조회 실패")).toBeVisible();
  });
});
