import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import type { KorTravelGeoResponse } from "../src/api/korTravelGeo";
import { bffApiPath } from "./bff-api-path";

/**
 * `/admin/features/new` — route-mocked depth specs (T-AUDIT-0616 후속).
 *
 * `e2e/features-new.spec.ts`는 라이브 smoke 렌더 + 동기 클라이언트 검증만 덮는다.
 * 본 spec은 백엔드/지오코더 호출이 필요한 **결정적 mutation·조회 경로**를 route mock으로
 * 분리한다:
 *   - POST /v1/admin/features 성공 → 수동 Feature 생성 알림 + 생성 Feature 링크
 *   - GET /v1/features/nearby 자동 조회(유효 좌표) → 중복 후보 렌더 / 빈 응답 / 재조회
 *   - POST /v1/admin/features 422·409 → 'Feature 작성 실패' 알림
 *   - POST :12501/v2/geocode, /v2/reverse → 후보 적용으로 좌표·주소 채움 / 실패 알림
 *
 * 모든 backend mock body는 생성 OpenAPI 스키마(`components["schemas"]`)에 바인딩해
 * mock-실계약 drift를 컴파일 타임에 잡는다. kor-travel-geo 응답은 손으로 정의한
 * `KorTravelGeoResponse`(components 스키마 아님)에 바인딩한다. 422/409 error body는
 * RFC7807 problem+json(rest-api.md §1.5)이라 충실한 components 스키마가 없어 LITERAL로
 * 둔다 — 단언은 클라이언트가 만든 메시지 substring('(HTTP nnn)')에 건다(결정적).
 *
 * NOTE: Playwright는 Windows 호스트에서만 실행된다. 지도(maplibre)는 VWorld key 없이
 * 회색 fallback으로 뜨므로 좌표는 지도 클릭이 아니라 lon/lat 입력 채우기로 설정한다
 * (updateCoord가 쓰는 동일 state 경로). 검증은 폼/알림 상태 중심.
 */

type AdminFeatureCreateRequest =
  components["schemas"]["AdminFeatureCreateRequest"];
type AdminManualFeatureCreateResponse =
  components["schemas"]["AdminManualFeatureCreateResponse"];
type CategoriesResponse = components["schemas"]["CategoriesResponse"];
type FeaturesNearbyResponse = components["schemas"]["FeaturesNearbyResponse"];
type NearbyFeatureSummary = components["schemas"]["NearbyFeatureSummary"];
type NearbyOriginSummary = components["schemas"]["NearbyOriginSummary"];
type Meta = components["schemas"]["Meta"];

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

function makeCreateResponse(
  featureId = "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
): AdminManualFeatureCreateResponse {
  return {
    data: {
      applied_field_count: 1,
      command_id: 1,
      creation_origin: "manual_admin",
      feature_id: featureId,
      row_revision: 1,
    },
    meta: { duration_ms: 1, request_id: "e2e-feature-create" },
  };
}

function makeNearby(
  overrides: Partial<NearbyFeatureSummary> = {},
): NearbyFeatureSummary {
  return {
    category: "01070300",
    distance_m: 42.5,
    feature_id: "visitkorea::poi::dup-1",
    kind: "place",
    lat: 37.5667,
    lon: 126.9782,
    name: "인근 중복 후보",
    ...overrides,
  };
}

function makeNearbyMeta(): Meta {
  return {
    duration_ms: 1,
    page: { page_size: 8, next_cursor: null, total: null },
    request_id: "e2e-nearby",
  };
}

function makeNearbyResponse(
  items: NearbyFeatureSummary[],
  origin: NearbyOriginSummary = { lon: 126.978, lat: 37.5665, radius_m: 150 },
): FeaturesNearbyResponse {
  return {
    data: { items, origin },
    meta: makeNearbyMeta(),
  };
}

/**
 * `v1/admin/features` glob은 페이지의 RSC document/navigation 요청과도 매칭된다.
 * admin-ops.spec의 가드를 그대로 미러해 document/_rsc/정적 자산만 continue하고,
 * mutation은 method+정규화된 API path로 분기한다.
 */
async function mockCreateRoute(
  page: Page,
  handler: (route: Route, body: AdminFeatureCreateRequest) => Promise<void>,
) {
  const state = { count: 0, bodies: [] as AdminFeatureCreateRequest[] };
  await page.route("**/v1/admin/features**", async (route) => {
    const request = route.request();
    if (request.resourceType() === "document") {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    if (
      url.pathname.startsWith("/_next/") ||
      url.pathname === "/favicon.ico" ||
      url.searchParams.has("_rsc")
    ) {
      await route.continue();
      return;
    }
    const apiPath = bffApiPath(request.url());
    if (request.method() === "POST" && apiPath === "/v1/admin/features") {
      state.count += 1;
      const body = request.postDataJSON() as AdminFeatureCreateRequest;
      state.bodies.push(body);
      await handler(route, body);
      return;
    }
    throw new Error(
      `Unhandled feature create route: ${request.method()} ${apiPath}`,
    );
  });
  return state;
}

/** 유효 좌표 입력 시 자동 발화하는 nearby GET을 mock한다(빈 items로 격리하거나 후보 반환). */
async function mockNearbyRoute(
  page: Page,
  response: (url: URL) => FeaturesNearbyResponse,
) {
  const state = { count: 0, urls: [] as URL[] };
  await page.route("**/v1/features/nearby**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (
      request.resourceType() === "document" ||
      url.pathname.startsWith("/_next/") ||
      url.pathname === "/favicon.ico" ||
      url.searchParams.has("_rsc")
    ) {
      await route.continue();
      return;
    }
    const apiPath = bffApiPath(request.url());
    if (request.method() !== "GET" || apiPath !== "/v1/features/nearby") {
      throw new Error(`Unhandled nearby route: ${request.method()} ${apiPath}`);
    }
    state.count += 1;
    state.urls.push(url);
    await fulfillJson(route, response(url));
  });
  return state;
}

async function mockGeoRoute(
  page: Page,
  path: "/v2/geocode" | "/v2/reverse",
  body: KorTravelGeoResponse | Record<string, unknown>,
  status = 200,
) {
  const state = { count: 0, bodies: [] as Record<string, unknown>[] };
  await page.route(`**${path}**`, async (route) => {
    const request = route.request();
    if (request.method() !== "POST") {
      await route.continue();
      return;
    }
    state.count += 1;
    state.bodies.push(request.postDataJSON() as Record<string, unknown>);
    await fulfillJson(route, body, status);
  });
  return state;
}

/** 좌표 입력으로 coord 활성화(지도 클릭 대신 — risk 항목 참고). */
async function fillCoord(page: Page, lon = "126.978", lat = "37.5665") {
  await page.getByRole("textbox", { name: "경도", exact: true }).fill(lon);
  await page.getByRole("textbox", { name: "위도", exact: true }).fill(lat);
}

test.describe("/admin/features/new (mocked routes)", () => {
  test.beforeEach(async ({ page }) => {
    await page.route("**/v1/categories**", async (route) => {
      const request = route.request();
      const apiPath = bffApiPath(request.url());
      if (request.method() !== "GET" || apiPath !== "/v1/categories") {
        throw new Error(
          `Unhandled categories route: ${request.method()} ${apiPath}`,
        );
      }
      const response: CategoriesResponse = {
        data: { include_counts: false, items: [] },
        meta: { duration_ms: 1, request_id: "e2e-feature-create-categories" },
      };
      await fulfillJson(route, response);
    });
  });

  test("제출 성공 — POST /v1/admin/features → Feature 생성 알림", async ({
    page,
  }) => {
    await mockNearbyRoute(page, () => makeNearbyResponse([]));
    const create = await mockCreateRoute(page, async (route, body) => {
      void body;
      await fulfillJson(route, makeCreateResponse(), 201);
    });

    await page.goto("/admin/features/new");

    await page
      .getByRole("textbox", { name: "이름", exact: true })
      .fill("새 장소");
    await page
      .getByRole("textbox", { name: "사유", exact: true })
      .fill("e2e 수동 생성");
    // category 기본값 '01070300' 그대로 유효. nearby 동작은 아래 전용 시나리오가 소유한다.
    await fillCoord(page);

    await page.getByRole("button", { name: "Feature 생성" }).click();

    await expect.poll(() => create.count).toBe(1);
    expect(create.bodies[0]).toMatchObject({
      kind: "place",
      name: "새 장소",
      category: "01070300",
      coord: { lon: 126.978, lat: 37.5665 },
      reason: "e2e 수동 생성",
      marker_icon: "marker",
      marker_color: "P-01",
    });
    expect(create.bodies[0]).not.toHaveProperty("feature_id");
    expect(create.bodies[0]).not.toHaveProperty("idempotency_key");
    expect(create.bodies[0]).not.toHaveProperty("operator");
    expect(create.bodies[0]).not.toHaveProperty("lifecycle_state");
    expect(create.bodies[0]).not.toHaveProperty("publication_state");
    expect(create.bodies[0]).not.toHaveProperty("quality_state");
    expect(create.bodies[0]).not.toHaveProperty("creation_origin");

    // 성공 Alert(role=status) + 생성 Feature 링크.
    const successAlert = page
      .getByRole("status")
      .filter({ hasText: "Feature 생성됨" });
    await expect(successAlert).toBeVisible();
    await expect(
      successAlert.getByRole("link", {
        name: "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
      }),
    ).toBeVisible();
  });

  test("중복 후보 — 유효 좌표 입력 시 GET /v1/features/nearby 자동 조회 + 후보 행 렌더", async ({
    page,
  }) => {
    const nearby = await mockNearbyRoute(page, () =>
      makeNearbyResponse([makeNearby()]),
    );

    await page.goto("/admin/features/new");
    await fillCoord(page);

    await expect.poll(() => nearby.count).toBeGreaterThanOrEqual(1);

    // 캡처한 쿼리 파라미터 검증.
    const firstUrl = nearby.urls[0];
    expect(firstUrl.searchParams.get("radius_m")).toBe("150");
    expect(firstUrl.searchParams.get("page_size")).toBe("8");
    expect(firstUrl.searchParams.get("sort")).toBe("distance");
    expect(firstUrl.searchParams.has("status")).toBe(false);

    // 후보 행: feature cell의 Link + distance .toFixed(1)+'m'.
    await expect(
      page.getByRole("link", { name: "인근 중복 후보" }),
    ).toBeVisible();
    await expect(page.getByText("42.5m")).toBeVisible();

    // 재조회 버튼 → 추가 GET 발화.
    await page.getByRole("button", { name: "재조회" }).click();
    await expect.poll(() => nearby.count).toBeGreaterThanOrEqual(2);
  });

  test("중복 후보 — items 빈 응답이면 '후보 없음' 표시", async ({ page }) => {
    const nearby = await mockNearbyRoute(page, () => makeNearbyResponse([]));

    await page.goto("/admin/features/new");
    await fillCoord(page);

    await expect.poll(() => nearby.count).toBeGreaterThanOrEqual(1);
    await expect(page.getByText("후보 없음")).toBeVisible();
  });

  test("422 검증 오류 — 서버 422 응답이 'Feature 작성 실패' 알림으로 노출", async ({
    page,
  }) => {
    await mockNearbyRoute(page, () => makeNearbyResponse([]));
    const create = await mockCreateRoute(page, async (route) => {
      // LITERAL problem+json (rest-api.md §1.5) — 충실한 components 스키마 없음.
      await fulfillJson(
        route,
        {
          type: "https://kor-travel-map/errors/validation",
          title: "Validation error",
          status: 422,
          detail: "category invalid",
          code: "VALIDATION_ERROR",
          request_id: "e2e-422",
          errors: [{ field: "category", message: "category invalid" }],
        },
        422,
      );
    });

    await page.goto("/admin/features/new");
    await page
      .getByRole("textbox", { name: "이름", exact: true })
      .fill("새 장소");
    await page
      .getByRole("textbox", { name: "사유", exact: true })
      .fill("e2e 수동 생성");
    await fillCoord(page);

    await page.getByRole("button", { name: "Feature 생성" }).click();

    await expect.poll(() => create.count).toBe(1);
    await expect(page.getByText("Feature 작성 실패")).toBeVisible();
    // 클라이언트가 만든 메시지: `category invalid (요청 번호 …)`.
    // 422는 detail("category invalid")이 필드 에러도 트리거하므로 role=alert가
    // 두 개(상단 페이지 알림 + 필드 에러) 렌더된다. 상단 알림(AlertTitle
    // "Feature 작성 실패")으로 한정해 strict-mode 위반을 피한다.
    await expect(
      page
        .getByRole("alert")
        .filter({ hasText: "Feature 작성 실패" })
        .filter({ hasText: "category invalid (요청 번호 e2e-422)" }),
    ).toBeVisible();
    await expect(page.locator("#create-category-error")).toHaveText(
      "category invalid",
    );
    // 성공 섹션은 렌더되지 않음.
    await expect(page.getByText("Feature 생성됨")).toHaveCount(0);
  });

  test("409 충돌 — 서버 409 응답이 'Feature 작성 실패' 알림으로 노출", async ({
    page,
  }) => {
    await mockNearbyRoute(page, () => makeNearbyResponse([]));
    const create = await mockCreateRoute(page, async (route) => {
      await fulfillJson(
        route,
        {
          type: "https://kor-travel-map/errors/lock-busy",
          title: "Conflict",
          status: 409,
          detail: "feature already exists",
          code: "MANUAL_FEATURE_EXACT_DUPLICATE",
          request_id: "e2e-409",
          details: {
            constraint: "uq_manual_feature_identity_claims_exact",
            existing_feature_id: "0198d9f1-7a31-7e52-8ea8-cb2548d3a891",
          },
        },
        409,
      );
    });

    await page.goto("/admin/features/new");
    await page
      .getByRole("textbox", { name: "이름", exact: true })
      .fill("새 장소");
    await page
      .getByRole("textbox", { name: "사유", exact: true })
      .fill("e2e 수동 생성");
    await fillCoord(page);

    await page.getByRole("button", { name: "Feature 생성" }).click();

    await expect.poll(() => create.count).toBe(1);
    await expect(page.getByText("Feature 작성 실패")).toBeVisible();
    await expect(
      page.getByRole("alert").filter({ hasText: "(요청 번호 e2e-409)" }),
    ).toBeVisible();
    await expect(
      page.getByText("같은 이름·종류·좌표의 수동 Feature가 이미 있습니다"),
    ).toBeVisible();
    await expect(page.getByText("Feature 생성됨")).toHaveCount(0);
  });

  test("정지오코딩 — 같은 이름의 리가 여러 곳이면 채우지 않고 고르게 한다", async ({
    page,
  }) => {
    const village = (sigungu: string, bjdCode: string, lon: number) => ({
      match_kind: "region",
      confidence: 0.98,
      address: {
        full: `${sigungu} 신흥리`,
        parcel_address: `${sigungu} 신흥리`,
        legal_dong_code: bjdCode,
      },
      region: { sigungu, sig_cd: bjdCode.slice(0, 5), bjd_cd: bjdCode },
      point: { lon, lat: 36.5 },
    });
    const geoBody: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        village("가군", "4311025021", 127.1),
        village("나군", "4413025022", 127.2),
        village("다군", "4513025023", 127.3),
        village("라군", "4613025024", 127.4),
        village("마군", "4713025025", 127.5),
      ],
    };
    await mockGeoRoute(page, "/v2/geocode", geoBody);
    await mockNearbyRoute(page, () => makeNearbyResponse([]));

    await page.goto("/admin/features/new");
    await page.getByLabel("주소 검색", { exact: true }).fill("신흥리");
    await page.getByRole("button", { name: "정지오코딩" }).click();

    const notice = page.getByText("주소를 하나로 정하지 못했습니다", {
      exact: false,
    });
    const lon = page.getByRole("textbox", { name: "경도", exact: true });
    await expect(notice).toBeVisible();
    await expect(lon).toHaveValue("");

    // 다섯 번째 후보도 목록에 있어 고를 수 있다.
    await page
      .getByLabel("지오코딩 후보")
      .getByRole("button")
      .filter({ hasText: "마군 신흥리" })
      .click();
    await expect(lon).toHaveValue("127.500000");
    await expect(notice).toBeHidden();
  });

  test("정지오코딩 — POST :12501/v2/geocode 후보 적용으로 좌표·주소 채움", async ({
    page,
  }) => {
    const geoBody: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        {
          match_kind: "road",
          confidence: 0.95,
          address: {
            road_address: "서울특별시 중구 세종대로 110",
            parcel_address: "태평로1가 31",
            legal_dong_code: "1114010300",
            road_name_code: "111404166007",
            admin_dong_code: "1114055000",
          },
          region: {
            sido: "서울특별시",
            sigungu: "중구",
            sig_cd: "11140",
            bjd_cd: "1114010300",
          },
          point: { lon: 126.9784, lat: 37.5665 },
        },
      ],
    };
    const geocode = await mockGeoRoute(page, "/v2/geocode", geoBody);
    // geocode가 좌표를 채우면 nearby가 자동 발화 → 격리용 빈 응답 mock.
    await mockNearbyRoute(page, () => makeNearbyResponse([]));

    await page.goto("/admin/features/new");
    await page.getByLabel("주소 검색", { exact: true }).fill("세종대로 110");
    await page.getByRole("button", { name: "정지오코딩" }).click();

    await expect.poll(() => geocode.count).toBe(1);
    expect(geocode.bodies[0]).toMatchObject({
      road_address: "세종대로 110",
      fallback: "api",
    });

    // applyCandidate가 첫 후보 자동 적용: updateCoord(toFixed(6)).
    await expect(
      page.getByRole("textbox", { name: "경도", exact: true }),
    ).toHaveValue("126.978400");
    await expect(
      page.getByRole("textbox", { name: "위도", exact: true }),
    ).toHaveValue("37.566500");
    await expect(
      page.getByRole("textbox", {
        name: "도로명 주소",
        exact: true,
      }),
    ).toHaveValue("서울특별시 중구 세종대로 110");

    // 후보 버튼 리스트 + 배지 카운트.
    await expect(page.getByRole("button", { name: /세종대로/ })).toBeVisible();
    await expect(page.getByText("1건")).toBeVisible();
  });

  test("두 번째 후보에 없는 값은 비우고, 사람이 넣은 값은 남긴다", async ({
    page,
  }) => {
    const first: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        {
          match_kind: "road",
          confidence: 0.95,
          address: {
            road_address: "서울특별시 중구 세종대로 110",
            parcel_address: "태평로1가 31",
            legal_dong_code: "1114010300",
            road_name_code: "111404166007",
            admin_dong_code: "1114055000",
          },
          region: { sigungu: "중구", sig_cd: "11140", admin_dong: "명동" },
          point: { lon: 126.9784, lat: 37.5665 },
        },
      ],
    };
    // 신뢰도가 낮아 자동으로 채우지 않는다. 앞은 좌표만 있고 뒤는 좌표도 없다.
    const second: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        {
          match_kind: "region",
          confidence: 0.5,
          address: { parcel_address: "충주시 용대리", legal_dong_code: null },
          region: { sig_cd: "43130" },
          point: { lon: 127.7437, lat: 37.1056 },
        },
        {
          match_kind: "region",
          confidence: 0.5,
          address: { parcel_address: "음성군 용대리" },
          region: { sig_cd: "43770" },
        },
      ],
    };
    let asked = 0;
    await page.route("**/v2/geocode**", async (route) => {
      asked += 1;
      await fulfillJson(route, asked === 1 ? first : second);
    });
    await mockNearbyRoute(page, () => makeNearbyResponse([]));
    const create = await mockCreateRoute(page, async (route) => {
      await fulfillJson(route, makeCreateResponse(), 201);
    });

    await page.goto("/admin/features/new");
    const box = (name: string) =>
      page.getByRole("textbox", { name, exact: true });
    const search = page.getByLabel("주소 검색", { exact: true });
    const pick = (text: string) =>
      page
        .getByLabel("지오코딩 후보")
        .getByRole("button")
        .filter({ hasText: text })
        .click();
    await box("이름").fill("새 장소");
    await box("사유").fill("e2e 수동 생성");
    await search.fill("세종대로 110");
    await page.getByRole("button", { name: "정지오코딩" }).click();
    await expect(box("도로명 주소")).toHaveValue(
      "서울특별시 중구 세종대로 110",
    );
    await expect(box("경도")).toHaveValue("126.978400");
    // 후보가 채운 칸을 사람이 고치면 그 값은 남는다.
    await page.getByRole("textbox", { name: "도로명 코드", exact: true }).fill("111404166008");

    await search.fill("용대리");
    await page.getByRole("button", { name: "정지오코딩" }).click();
    await pick("충주시 용대리");
    await expect(box("경도")).toHaveValue("127.743700");
    await expect(box("도로명 주소")).toHaveValue("");
    await expect(page.getByRole("textbox", { name: "도로명 코드", exact: true })).toHaveValue(
      "111404166008",
    );

    await page.getByRole("button", { name: "Feature 생성" }).click();
    await expect.poll(() => create.count).toBe(1);
    expect(create.bodies[0]).toMatchObject({
      coord: { lon: 127.7437, lat: 37.1056 },
      sigungu_code: "43130",
      address: { legal: "충주시 용대리" },
    });
    expect(create.bodies[0]).not.toHaveProperty("legal_dong_code");
    expect(create.bodies[0]).not.toHaveProperty("admin_dong_code");
    expect(create.bodies[0].address).not.toHaveProperty("road");
    expect(create.bodies[0].address).not.toHaveProperty("bjd_code");
    expect(create.bodies[0].address).not.toHaveProperty("admin");

    // 좌표가 없는 후보를 고르면 앞 후보의 좌표도 비운다.
    await pick("음성군 용대리");
    await expect(box("경도")).toHaveValue("");
    await expect(box("위도")).toHaveValue("");

    // 사람이 넣은 좌표는 남는다.
    await fillCoord(page, "127.6", "36.9");
    await pick("충주시 용대리");
    await expect(box("경도")).toHaveValue("127.743700");
    await fillCoord(page, "127.6", "36.9");
    await pick("음성군 용대리");
    await expect(box("경도")).toHaveValue("127.6");
    await expect(box("위도")).toHaveValue("36.9");
  });

  test("좌표를 옮긴 뒤 역지오코딩이 빈 답이면 앞 후보의 주소와 코드를 비운다", async ({
    page,
  }) => {
    await mockGeoRoute(page, "/v2/geocode", {
      status: "ok",
      candidates: [
        {
          match_kind: "road",
          confidence: 0.95,
          address: {
            road_address: "서울특별시 중구 세종대로 110",
            legal_dong_code: "1114010300",
            road_name_code: "111404166007",
          },
          region: { sig_cd: "11140" },
          point: { lon: 126.9784, lat: 37.5665 },
        },
      ],
    });
    const reverse = await mockGeoRoute(page, "/v2/reverse", {
      status: "not_found",
      candidates: [],
    });
    await mockNearbyRoute(page, () => makeNearbyResponse([]));

    await page.goto("/admin/features/new");
    const box = (name: string) =>
      page.getByRole("textbox", { name, exact: true });
    await page.getByLabel("주소 검색", { exact: true }).fill("세종대로 110");
    await page.getByRole("button", { name: "정지오코딩" }).click();
    await expect(box("도로명 주소")).toHaveValue(
      "서울특별시 중구 세종대로 110",
    );
    const roadNameCode = page.getByRole("textbox", { name: "도로명 코드", exact: true });
    await roadNameCode.fill("111404166008");

    await fillCoord(page, "127.6", "36.9");
    await page.getByRole("button", { name: "역지오코딩" }).click();
    await expect.poll(() => reverse.count).toBe(1);

    await expect(box("도로명 주소")).toHaveValue("");
    await expect(page.getByRole("textbox", { name: "법정동 코드", exact: true })).toHaveValue("");
    // 사람이 넣은 좌표와 코드는 남는다.
    await expect(box("경도")).toHaveValue("127.6");
    await expect(box("위도")).toHaveValue("36.9");
    await expect(roadNameCode).toHaveValue("111404166008");
  });

  test("지연된 정지오코딩 후보는 응답 대기 중 수정한 코드를 되돌리지 않는다", async ({
    page,
  }) => {
    let requestCount = 0;
    let releaseGeocode!: () => void;
    const geocodeReleased = new Promise<void>((resolve) => {
      releaseGeocode = resolve;
    });
    const geoBody: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        {
          match_kind: "road",
          confidence: 0.95,
          address: {
            road_address: "서울특별시 중구 세종대로 110",
          },
        },
      ],
    };
    await page.route("**/v2/geocode**", async (route) => {
      if (route.request().method() !== "POST") {
        await route.continue();
        return;
      }
      requestCount += 1;
      await geocodeReleased;
      await fulfillJson(route, geoBody);
    });

    await page.goto("/admin/features/new");
    const roadNameCode = page.getByRole("textbox", { name: "도로명 코드", exact: true });
    await roadNameCode.fill("111404166007");
    await page.getByLabel("주소 검색", { exact: true }).fill("세종대로 110");
    await page.getByRole("button", { name: "정지오코딩" }).click();
    await expect.poll(() => requestCount).toBe(1);

    await roadNameCode.fill("111404166008");
    releaseGeocode();

    await expect(
      page.getByRole("textbox", {
        name: "도로명 주소",
        exact: true,
      }),
    ).toHaveValue("서울특별시 중구 세종대로 110");
    await expect(roadNameCode).toHaveValue("111404166008");
  });

  test("역지오코딩 — 유효 좌표에서 POST :12501/v2/reverse 후보 적용", async ({
    page,
  }) => {
    const geoBody: KorTravelGeoResponse = {
      status: "ok",
      candidates: [
        {
          match_kind: "reverse",
          distance_m: 5.0,
          address: {
            road_address: "서울특별시 중구 세종대로 110",
            legal_dong_code: "1114010300",
            road_name_code: "111404166007",
          },
          region: {
            sido: "서울특별시",
            sigungu: "중구",
            sig_cd: "11140",
          },
          point: { lon: 126.978, lat: 37.5665 },
        },
      ],
    };
    const reverse = await mockGeoRoute(page, "/v2/reverse", geoBody);
    await mockNearbyRoute(page, () => makeNearbyResponse([]));

    await page.goto("/admin/features/new");
    // 유효 좌표 입력 → coord 유효 → 역지오코딩 버튼 enabled(disabled={!coord||pending}).
    await fillCoord(page);
    await page.getByRole("button", { name: "역지오코딩" }).click();

    await expect.poll(() => reverse.count).toBe(1);
    expect(reverse.bodies[0]).toMatchObject({
      lon: 126.978,
      lat: 37.5665,
      include_region: true,
      include_zipcode: true,
      radius_m: 100,
    });

    await expect(
      page.getByRole("textbox", {
        name: "도로명 주소",
        exact: true,
      }),
    ).toHaveValue("서울특별시 중구 세종대로 110");
    await expect(page.getByRole("button", { name: /세종대로/ })).toBeVisible();
  });

  test("정지오코딩 실패 — :12501 5xx 응답이 'Feature 작성 실패' 알림으로 노출", async ({
    page,
  }) => {
    const geocode = await mockGeoRoute(
      page,
      "/v2/geocode",
      { detail: "upstream down" },
      502,
    );

    await page.goto("/admin/features/new");
    await page.getByLabel("주소 검색", { exact: true }).fill("세종대로 110");
    await page.getByRole("button", { name: "정지오코딩" }).click();

    await expect.poll(() => geocode.count).toBe(1);
    // 동일 destructive Alert; formError가 null이면 AlertDescription = korTravelGeoError.
    await expect(page.getByText("Feature 작성 실패")).toBeVisible();
    await expect(
      page
        .getByRole("alert")
        .filter({ hasText: "upstream down (HTTP 502)" }),
    ).toBeVisible();
  });
});

test.describe("신규 Feature 분류", () => {
  const category = (page: Page) => page.getByRole("combobox", { name: "카테고리" });
  const submit = (page: Page) => page.getByRole("button", { name: "Feature 생성" });

  async function openForm(page: Page, unavailable = false) {
    const response: CategoriesResponse = {
      data: {
        include_counts: false,
        items: [{
          code: "01080100", label: "정원", depth: 3, path: ["관광", "자연", "정원"],
          parent_code: "01080000", is_active: true, maki_icon: "garden", sort_order: 1,
          tier1_code: "01", tier1_name: "관광", tier2_code: "08", tier2_name: "자연",
          tier3_code: "01", tier3_name: "정원", tier4_code: "00", tier4_name: null,
        }],
      },
      meta: { duration_ms: 1, request_id: "create-catalog" },
    };
    await page.route("**/v1/categories**", (route) =>
      unavailable ? fulfillJson(route, { request_id: "catalog-down" }, 503) : fulfillJson(route, response),
    );
    await mockNearbyRoute(page, () => makeNearbyResponse([]));
    const create = await mockCreateRoute(page, (route) => fulfillJson(route, makeCreateResponse(), 201));
    await page.goto("/admin/features/new");
    if (unavailable) {
      await expect(page.getByText("카테고리 목록을 불러오지 못했습니다")).toBeVisible();
    } else {
      await expect(category(page).locator('option[value="01080100"]')).toHaveText("01080100 · 관광 > 자연 > 정원");
    }
    await page.getByRole("textbox", { name: "이름", exact: true }).fill("숲 정원");
    await page.getByRole("textbox", { name: "사유", exact: true }).fill("분류 확인");
    await fillCoord(page);
    return create;
  }

  test("목록에서 사라진 기본 코드는 생성을 막고 경로를 보고 고른 분류는 저장한다", async ({ page }) => {
    const create = await openForm(page);
    await submit(page).click();
    await expect(page.getByText(/목록에 있는 카테고리를 선택하세요/)).toBeVisible();
    expect(create.count).toBe(0);
    await category(page).selectOption("01080100");
    await submit(page).click();
    await expect(page.getByText("Feature 생성됨")).toBeVisible();
    expect(create.bodies[0]?.category).toBe("01080100");
  });

  test("카테고리 서버 장애를 알리고 현재 코드로 장소를 만들 수 있다", async ({ page }) => {
    const create = await openForm(page, true);
    await expect(category(page)).toHaveValue("01070300");
    await expect(page.getByRole("alert").filter({ hasText: "catalog-down" })).toBeVisible();
    await submit(page).click();
    await expect(page.getByText("Feature 생성됨")).toBeVisible();
    expect(create.bodies[0]?.category).toBe("01070300");
  });

  test("장소에서 행사로 전환하면 분류는 유지하고 장소 전용 상세는 보내지 않는다", async ({ page }) => {
    const create = await openForm(page);
    await category(page).selectOption("01080100");
    const placeKind = page.getByRole("combobox", { name: "장소 종류" });
    await placeKind.selectOption("park");
    await page.getByRole("combobox", { name: "Feature 종류" }).selectOption("event");
    await expect(placeKind).toHaveCount(0);
    await expect(category(page)).toHaveValue("01080100");
    await page.getByLabel("주최", { exact: true }).fill("정원 모임");
    await page.getByLabel("행사 상태").selectOption("scheduled");
    await submit(page).click();
    await expect(page.getByText("Feature 생성됨")).toBeVisible();
    expect(create.bodies[0]).toMatchObject({
      category: "01080100", kind: "event", detail: { organizer: "정원 모임", event_status: "scheduled" },
    });
    expect(create.bodies[0]?.detail).not.toHaveProperty("place_kind");
  });
});
