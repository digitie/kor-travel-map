import { expect, type Page, type Route, test } from "@playwright/test";

import type { components } from "../src/api/types";
import { expectDetailPanelAboveScaleControl } from "./map-control-assertions";
import { mockOpsDatasetCatalog } from "./ops-dataset-catalog-mock";
import { installInertOpsLiveWebSocket } from "./ws-isolation";

// 손으로 쓴 record shape 대신 **생성된 OpenAPI 스키마**에 바인딩한다(admin-ops.spec
// idiom). 백엔드 DTO가 바뀌면 mock factory가 타입 불일치로 컴파일 실패 → mock-실계약
// drift 감지. 본 spec은 features.spec(스모크)이 다루지 않는 *route-mocked 깊이*만 추가한다:
//   - map<->table 탭 토글 + 두 뷰가 동일 bbox 데이터를 공유(featureViewMode Zustand)
//   - table row 클릭 선택 → 지도 탭에서 상세 패널(marker-click 대체 경로)
//   - bbox list 쿼리 5xx → destructive Alert(role=alert) + 상태 배지
//   - count=0 명시 empty 상태(헤더 배지 + 테이블 빈 메시지)
//   - 초기 bbox fetch 1회 + kind 필터 토글 시 kind= 파라미터로 결정적 refetch
type AdminFeatureMapItem = components["schemas"]["AdminFeatureMapItem"];
type AdminFeaturesInBoundsResponse =
  components["schemas"]["AdminFeaturesInBoundsResponse"];
type Meta = components["schemas"]["Meta"];
type FeaturePriceResponse = components["schemas"]["FeaturePriceResponse"];
type AdminFeatureDetailFeatureRecord =
  components["schemas"]["AdminFeatureDetailFeatureRecord"];
type AdminFeatureDetailResponse =
  components["schemas"]["AdminFeatureDetailResponse"];
type AdminFeatureDetailSourceRecord =
  components["schemas"]["AdminFeatureDetailSourceRecord"];
type CurationItemView = components["schemas"]["AdminCurationItemView"];

const FEATURE_ID = "mock-provider::mock-dataset::seoul-place-1";
const MOCK_NAME = "Seoul Mock Place";
const MOCK_UPDATED_AT = "2026-06-16T00:00:00.000Z";

function makeMeta(overrides: Partial<Meta> = {}): Meta {
  return {
    cluster: null,
    duration_ms: 1,
    page: null,
    request_id: "e2e-features-map",
    ...overrides,
  };
}

function makeAdminFeatureMapItem(
  overrides: Partial<AdminFeatureMapItem> = {},
): AdminFeatureMapItem {
  return {
    category: "01070300",
    feature_id: FEATURE_ID,
    kind: "place",
    lat: 37.5665,
    lon: 126.978,
    marker_color: "P-01",
    marker_icon: "marker",
    name: MOCK_NAME,
    lifecycle_state: "active",
    publication_state: "published",
    quality_state: "valid",
    ...overrides,
  };
}

function makeAdminFeaturesInBoundsResponse(
  items: AdminFeatureMapItem[],
  clustered = false,
): AdminFeaturesInBoundsResponse {
  const single = items.length === 1 ? items[0] : undefined;
  return {
    data: {
      clusters:
        clustered && items.length > 0
          ? [
              {
                cluster_key: "1100000000",
                feature_count: items.length,
                singleton: single
                  ? {
                      feature_id: single.feature_id,
                      name: single.name,
                      kind: single.kind,
                      category: single.category,
                      marker_icon: single.marker_icon,
                      marker_color: single.marker_color,
                      lon: single.lon ?? 126.978,
                      lat: single.lat ?? 37.5665,
                    }
                  : null,
                lat: items[0]?.lat ?? 37.5665,
                lon: items[0]?.lon ?? 126.978,
              },
            ]
          : [],
      coverage: {
        limit: 2000,
        returned: clustered && items.length > 0 ? 1 : items.length,
      },
      items: clustered ? [] : items,
      mode: clustered ? "clusters" : "items",
      truncated: false,
    },
    meta: makeMeta({
      cluster: { cluster_unit: "sido", drill_down_unit: "sigungu" },
    }),
  };
}

async function setMapZoom(page: Page, zoom: number, center?: [number, number]) {
  await expect
    .poll(
      () =>
        page.evaluate(() => {
          const container = document.querySelector(
            '[data-testid="map-canvas-container"]',
          ) as
            | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
            | null;
          return Boolean(container?._maplibreMap);
        }),
      { timeout: 20_000 },
    )
    .toBe(true);
  await page.evaluate(
    ({ nextZoom, nextCenter }) => {
      const container = document.querySelector(
        '[data-testid="map-canvas-container"]',
      ) as (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map }) | null;
      container?._maplibreMap?.jumpTo({
        ...(nextCenter ? { center: nextCenter } : {}),
        zoom: nextZoom,
      });
    },
    { nextCenter: center, nextZoom: zoom },
  );
}

async function mapZoom(page: Page): Promise<number> {
  return page.evaluate(() => {
    const container = document.querySelector(
      '[data-testid="map-canvas-container"]',
    ) as (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map }) | null;
    return container?._maplibreMap?.getZoom() ?? Number.NaN;
  });
}

/**
 * maplibre canvas(tabindex=0)에서 Tab을 한 번 누른다. DOM 마커는 같은 canvas container의
 * canvas 뒤에 붙으므로, 키보드 사용자가 지도에서 다음 Tab으로 닿는 첫 요소가 마커다.
 */
async function tabFromMapCanvas(page: Page) {
  const canvas = page.locator("canvas.maplibregl-canvas");
  await canvas.focus();
  await expect(canvas).toBeFocused();
  await page.keyboard.press("Tab");
}

function makeAdminSource(
  overrides: Partial<AdminFeatureDetailSourceRecord> = {},
): AdminFeatureDetailSourceRecord {
  return {
    confidence: 0.97,
    dataset_key: "admin-dataset",
    expires_at: null,
    fetched_at: MOCK_UPDATED_AT,
    imported_at: MOCK_UPDATED_AT,
    observed_at: MOCK_UPDATED_AT,
    linked_at: MOCK_UPDATED_AT,
    match_method: "natural_key",
    provider: "admin-provider",
    raw_data: { admin_source_marker: "admin-source-visible" },
    raw_payload_hash: "admin-map-source-hash",
    source_entity_id: "admin-map-entity",
    source_entity_key: "admin-provider::admin-dataset::admin-map-entity",
    source_entity_type: "place",
    source_record_key: "admin-provider::admin-dataset::admin-map-record",
    source_role: "enrichment",
    ...overrides,
  };
}

function makeAdminCuration(
  overrides: Partial<CurationItemView> = {},
): CurationItemView {
  return {
    accepted_link_decision_id: "admin-map-decision-id",
    address: { road: "세종대로 110" },
    address_hint: "서울 중구",
    archived_at: null,
    collection_id: "admin-map-collection-id",
    collection_key: "admin-map-only-collection",
    command_etag: '"1"',
    created_at: MOCK_UPDATED_AT,
    created_by: "e2e-admin",
    curation_item_id: "admin-map-curation-item",
    curation_relation: "primary_stop",
    current_import_row_id: "admin-map-import-row-id",
    dataset_key: "admin-dataset",
    edition_key: "2026",
    external_item_id: "admin-map-official-item",
    external_component_id: "primary",
    feature_category: "01070300",
    feature_id: FEATURE_ID,
    feature_kind: "place",
    feature_name: MOCK_NAME,
    item_summary: "admin-only map membership summary",
    item_title: "Admin-only map membership",
    lat: 37.5665,
    link_actor: "e2e-admin",
    link_decided_at: MOCK_UPDATED_AT,
    link_evidence: { source: "e2e-explicit" },
    link_match_basis: "csv_explicit_feature_id",
    link_resolver_version: "curation-link-v1",
    lon: 126.978,
    metadata: { visibility: "admin_only" },
    place_name: MOCK_NAME,
    provider: "admin-provider",
    provider_dataset_id: 703,
    reuse_policy: "manual_review",
    row_revision: "1",
    sort_order: 9,
    source_name: "Admin map source",
    source_present: true,
    source_record_key: "admin-provider::admin-dataset::admin-map-record",
    source_url: "https://example.test/admin-map-source",
    status: "candidate",
    theme_group: "admin map group",
    theme_name: "Admin map theme",
    theme_slug: "admin-map-theme",
    title: "Admin-only map collection",
    updated_at: MOCK_UPDATED_AT,
    updated_by: "e2e-admin",
    ...overrides,
  };
}

function makeAdminFeatureDetailResponse(
  featureOverrides: Partial<AdminFeatureDetailFeatureRecord> = {},
): AdminFeatureDetailResponse {
  return {
    data: {
      curations: [makeAdminCuration()],
      feature: {
        address: { road: "세종대로 110" },
        category: "01070300",
        created_at: MOCK_UPDATED_AT,
        detail: { source: "e2e-admin-mock" },
        feature_id: FEATURE_ID,
        kind: "place",
        lat: 37.5665,
        lon: 126.978,
        name: MOCK_NAME,
        raw_refs: [],
        row_revision: 1,
        lifecycle_state: "active",
        publication_state: "published",
        quality_state: "valid",
        updated_at: MOCK_UPDATED_AT,
        urls: {},
        ...featureOverrides,
      },
      files: [],
      issues: [],
      overrides: [],
      sources: [makeAdminSource()],
      state_transitions: [],
    },
    meta: makeMeta({ request_id: "e2e-admin-feature-detail" }),
  };
}

function makeFeaturePriceResponse(): FeaturePriceResponse {
  const point = {
    dataset_display_name: "OpiNet 유가",
    dataset_key: "opinet_gas_station",
    known_at: "2026-06-26T06:23:00.000Z",
    observed_at: "2026-06-26T06:18:00.000Z",
    price_domain: "opinet_gas_station",
    product_key: "gasoline",
    product_name: "휘발유",
    provider: "kor-travel-transport",
    provider_dataset_id: 201,
    source_product_key: "B027",
    source_product_name: "휘발유",
    unit: "KRW/L",
    value_number: 1820,
  };
  return {
    data: {
      current: [point],
      feature_id: FEATURE_ID,
      history: [point],
      is_stale: false,
      latest_at: "2026-06-26T06:18:00.000Z",
    },
    meta: makeMeta({ request_id: "e2e-feature-price" }),
  };
}

async function fulfillJson(route: Route, body: unknown, status = 200) {
  await route.fulfill({
    body: JSON.stringify(body),
    contentType: "application/json",
    status,
  });
}

interface FeaturesRouteOptions {
  /** 200 list 응답으로 돌려줄 feature 목록. */
  items?: AdminFeatureMapItem[];
  /** price card 응답 override. */
  price?: FeaturePriceResponse;
  /** list 쿼리에 강제할 HTTP status (500 등 에러 표면 검증용). */
  listStatus?: number;
  /** 5xx 본문은 envelope이 아니라 plain text(ApiClientError가 response.text() 사용). */
  listErrorBody?: string;
  /** admin 단건 상세 응답 override. */
  adminDetail?: AdminFeatureDetailResponse;
  /** admin 단건 상세 실패 상태. */
  adminDetailStatus?: number;
}

/**
 * Admin 지도·상세·price가 쓰는 `**​/v1/admin/features/**` 요청을 단일
 * 핸들러에서 pathname으로 분기한다. RSC/document 요청은 route.continue()
 * (admin-ops idiom).
 * 반환된 카운터로 요청 shape를 expect.poll 단언한다.
 */
async function mockFeatureRoutes(
  page: Page,
  options: FeaturesRouteOptions = {},
) {
  await mockOpsDatasetCatalog(page);
  const items = options.items ?? [makeAdminFeatureMapItem()];
  const requests = {
    list: 0,
    cluster: 0,
    adminDetail: 0,
    price: 0,
    /** list 쿼리마다 url.searchParams.getAll("kind") 기록 — 마지막 요청 shape 검증용. */
    listKinds: [] as string[][],
    /** cluster 쿼리마다 url.searchParams.getAll("kind") 기록 — 저zoom shape 검증용. */
    clusterKinds: [] as string[][],
    /** route/area geometry 요청 여부 기록. */
    listIncludeGeometry: [] as string[],
    /** 직교 상태 축 필터 요청 shape. */
    listLifecycleStates: [] as string[][],
    listPublicationStates: [] as string[][],
    listQualityStates: [] as string[][],
    clusterLifecycleStates: [] as string[][],
    clusterPublicationStates: [] as string[][],
    clusterQualityStates: [] as string[][],
  };

  await page.route("**/v1/admin/features/**", async (route) => {
    const request = route.request();
    if (request.resourceType() === "document") {
      await route.continue();
      return;
    }
    const url = new URL(request.url());
    if (url.searchParams.has("_rsc")) {
      await route.continue();
      return;
    }

    // price: `/v1/admin/features/{id}/price`
    if (url.pathname.endsWith("/price")) {
      requests.price += 1;
      await fulfillJson(route, options.price ?? makeFeaturePriceResponse());
      return;
    }

    // item/cluster: `/v1/admin/features/in-bounds` 또는 BFF proxy.
    if (
      url.pathname === "/v1/admin/features/in-bounds" ||
      url.pathname === "/api/proxy/v1/admin/features/in-bounds"
    ) {
      // 서버 규칙 미러(_resolve_admin_cluster_unit): zoom 부재 또는 >=14 → items,
      // zoom<=13 → cluster. (client가 zoom을 items 모드에서도 항상 보내므로
      // 존재 여부만으로는 더 이상 구분할 수 없다.)
      const zoomParam = url.searchParams.get("zoom");
      const clustered = zoomParam !== null && Number(zoomParam) <= 13;
      if (clustered) {
        requests.cluster += 1;
        requests.clusterKinds.push(url.searchParams.getAll("kind"));
        requests.clusterLifecycleStates.push(
          url.searchParams.getAll("lifecycle_state"),
        );
        requests.clusterPublicationStates.push(
          url.searchParams.getAll("publication_state"),
        );
        requests.clusterQualityStates.push(
          url.searchParams.getAll("quality_state"),
        );
      } else {
        requests.list += 1;
        requests.listKinds.push(url.searchParams.getAll("kind"));
        requests.listLifecycleStates.push(
          url.searchParams.getAll("lifecycle_state"),
        );
        requests.listPublicationStates.push(
          url.searchParams.getAll("publication_state"),
        );
        requests.listQualityStates.push(
          url.searchParams.getAll("quality_state"),
        );
        requests.listIncludeGeometry.push(
          url.searchParams.get("include_geometry") ?? "",
        );
      }
      if (options.listStatus && options.listStatus >= 400) {
        await route.fulfill({
          body: options.listErrorBody ?? "internal error",
          contentType: "text/plain",
          status: options.listStatus,
        });
        return;
      }
      await fulfillJson(
        route,
        makeAdminFeaturesInBoundsResponse(items, clustered),
      );
      return;
    }

    // detail: `/v1/admin/features/{id}`
    if (
      url.pathname.startsWith("/v1/admin/features/") ||
      url.pathname.startsWith("/api/proxy/v1/admin/features/")
    ) {
      requests.adminDetail += 1;
      if (options.adminDetailStatus && options.adminDetailStatus >= 400) {
        await fulfillJson(
          route,
          { detail: "admin feature 상세 실패" },
          options.adminDetailStatus,
        );
        return;
      }
      await fulfillJson(
        route,
        options.adminDetail ?? makeAdminFeatureDetailResponse(),
      );
      return;
    }

    throw new Error(
      `Unhandled admin features route: ${request.method()} ${url}`,
    );
  });

  return requests;
}

test.describe("/features map interactions", () => {
  test.beforeEach(async ({ page }) => {
    await installInertOpsLiveWebSocket(page);
  });

  test("map<->table 탭 토글 — 두 뷰가 같은 bbox 데이터를 공유", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");
    await expect(
      page.getByRole("heading", { level: 1, name: "Feature 지도" }),
    ).toBeVisible();
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await setMapZoom(page, 14, [126.978, 37.5665]);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);

    const mapTab = page.getByRole("tab", { name: "지도" });
    const tableTab = page.getByRole("tab", { name: "테이블" });

    // 기본 진입은 '지도'(featureViewMode 기본값 'map'). features.spec가 map=selected를
    // 단언하므로 여기서는 table 탭이 아직 비선택인 것만 확인 후 토글로 진입한다.
    await expect(tableTab).toHaveAttribute("aria-selected", "false");

    // '테이블' 탭으로 전환 → base-ui Tabs aria-selected 토글(setFeatureViewMode 반영).
    await tableTab.click();
    await expect(tableTab).toHaveAttribute("aria-selected", "true");
    await expect(mapTab).toHaveAttribute("aria-selected", "false");

    // 가상화 테이블 → 명시 role=table + aria-label로 한정(native role 죽음). 4종 columnheader.
    const table = page.getByRole("table", { name: "이름순 feature" });
    for (const column of ["이름", "종류", "상태", "좌표"]) {
      await expect(
        table.getByRole("columnheader", { name: column }),
      ).toBeVisible();
    }
    // map 뷰와 동일 queryKey(list 쿼리)가 table에도 동일 데이터를 공급함을 확인.
    await expect(table.getByRole("cell", { name: MOCK_NAME })).toBeVisible();

    // 다시 '지도' 탭 → aria-selected 토글 복귀 + map-canvas-container attached.
    // (NOTE: URL ?view= 동기화는 소스에 없음 — featureViewMode는 Zustand 전용.)
    await mapTab.click();
    await expect(mapTab).toHaveAttribute("aria-selected", "true");
    await expect(tableTab).toHaveAttribute("aria-selected", "false");
    await expect(page.getByTestId("map-canvas-container")).toBeAttached();
  });

  test("서버 상한에서 잘린 목록은 테이블에서 정렬하지 않는다", async ({ page }) => {
    await mockFeatureRoutes(page);
    await page.route("**/v1/admin/features/in-bounds**", async (route) => {
      const response = makeAdminFeaturesInBoundsResponse([makeAdminFeatureMapItem()]);
      await fulfillJson(route, { ...response, data: { ...response.data, truncated: true } });
    });

    await page.goto("/features");
    await setMapZoom(page, 14, [126.978, 37.5665]);
    await expect(page.getByTestId("features-partial-indicator")).toBeVisible();
    await page.getByRole("tab", { name: "테이블" }).click();
    const table = page.getByRole("table", { name: "feature", exact: true });
    await expect(table.getByRole("cell", { name: MOCK_NAME })).toBeVisible();
    await expect(table.getByRole("columnheader").getByRole("button")).toHaveCount(0);
  });

  test("고zoom 기본 notice 조회는 geometry SQL을 요청하지 않는다", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");
    await setMapZoom(page, 14);

    await expect.poll(() => requests.listIncludeGeometry.at(-1)).toBe("false");

    // 빈 kind set은 API에서 "전체 kind"이므로 route/area geometry도 다시 포함한다.
    const kindFilter = page.getByTestId("kind-filter");
    await kindFilter
      .getByRole("button", { name: "공지", exact: true })
      .click();
    await expect.poll(() => requests.listIncludeGeometry.at(-1)).toBe("true");
  });

  test("VWorld raster sourcedata를 무시하고 source tile 중복도 marker 전에 제거한다", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");
    await setMapZoom(page, 16, [126.978, 37.5665]);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);

    const sourceId = "kor-feature-clusters";
    await expect
      .poll(() =>
        page.evaluate((id) => {
          const container = document.querySelector(
            '[data-testid="map-canvas-container"]',
          ) as
            | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
            | null;
          const map = container?._maplibreMap;
          return Boolean(map?.getSource(id) && map.isSourceLoaded(id));
        }, sourceId),
      )
      .toBe(true);
    // isSourceLoaded는 빈 이전 source에도 true일 수 있다. 실제 worker tile에 현재
    // feature가 반영되고 idle fallback이 DOM marker까지 만든 뒤 이벤트 계측을 시작한다.
    await expect
      .poll(() =>
        page.evaluate((id) => {
          const container = document.querySelector(
            '[data-testid="map-canvas-container"]',
          ) as
            | (HTMLElement & {
                _maplibreMap?: import("maplibre-gl").Map;
              })
            | null;
          return container?._maplibreMap?.querySourceFeatures(id).length ?? 0;
        }, sourceId),
      )
      .toBeGreaterThan(0);
    await expect(
      page.getByRole("button", { name: new RegExp(MOCK_NAME) }),
    ).toBeVisible();
    // production build의 VWorld raster worker는 feature marker가 보인 뒤에도 타일을
    // 마저 읽을 수 있다. 이때 늦은 map idle updater가 아래 인위적 sourcedata 계측
    // 창에 섞이지 않도록 실제 tile 안정화를 기다린다.
    await expect
      .poll(() =>
        page.evaluate(() => {
          const container = document.querySelector(
            '[data-testid="map-canvas-container"]',
          ) as
            | (HTMLElement & {
                _maplibreMap?: import("maplibre-gl").Map;
              })
            | null;
          const map = container?._maplibreMap;
          return Boolean(map?.areTilesLoaded() && !map.isMoving());
        }),
      )
      .toBe(true);

    const calls = await page.evaluate(async (id) => {
      const container = document.querySelector(
        '[data-testid="map-canvas-container"]',
      ) as (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map }) | null;
      if (!container?._maplibreMap)
        throw new Error("maplibre map is not ready");
      const map = container._maplibreMap;

      type InstrumentedMap = {
        fire: (type: string, properties: Record<string, unknown>) => unknown;
        querySourceFeatures: (
          sourceId: string,
        ) => ReturnType<typeof map.querySourceFeatures>;
      };
      const instrumentedMap = map as unknown as InstrumentedMap;
      const nextFrame = () =>
        new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      // areTilesLoaded()는 true가 된 직후의 실제 idle event보다 먼저 관측될 수 있다.
      // repaint로 idle cycle을 하나 확정하고 그 handler의 rAF까지 비운 뒤 계측한다.
      await new Promise<void>((resolve, reject) => {
        const onIdle = () => {
          window.clearTimeout(timeout);
          resolve();
        };
        const timeout = window.setTimeout(() => {
          map.off("idle", onIdle);
          reject(new Error("map idle cycle did not settle"));
        }, 5_000);
        map.once("idle", onIdle);
        map.triggerRepaint();
      });
      await nextFrame();
      await nextFrame();
      const originalQuery = instrumentedMap.querySourceFeatures.bind(map);
      let queryCalls = 0;
      let sourceFeatureCount = 0;
      let forceEmptyFeatureSource = false;
      instrumentedMap.querySourceFeatures = (nextSourceId: string) => {
        if (nextSourceId === id) queryCalls += 1;
        const features = originalQuery(nextSourceId);
        if (nextSourceId === id) sourceFeatureCount = features.length;
        if (nextSourceId !== id) return features;
        return forceEmptyFeatureSource ? [] : [...features, ...features];
      };
      const fireSourceData = (
        nextSourceId: string,
        isSourceLoaded: boolean,
      ) => {
        instrumentedMap.fire("sourcedata", {
          dataType: "source",
          isSourceLoaded,
          sourceDataType: "content",
          sourceId: nextSourceId,
        });
      };

      try {
        fireSourceData("vworld-raster-test", true);
        await nextFrame();
        const afterRaster = queryCalls;

        fireSourceData(id, false);
        await nextFrame();
        const afterUnloadedFeatureSource = queryCalls;

        fireSourceData(id, true);
        await nextFrame();
        const duplicateBadgeCount = Array.from(
          container.querySelectorAll('.maplibregl-marker [aria-hidden="true"]'),
        ).filter((element) => element.textContent === "2").length;

        // source worker 교체 중 일시적으로 빈 결과가 보이는 운영 race를 결정적으로
        // 재현한다. loaded sourcedata의 rAF가 marker를 지운 뒤, 안정된 idle에서 실제
        // source를 다시 읽어 DOM marker를 복구해야 한다.
        forceEmptyFeatureSource = true;
        fireSourceData(id, true);
        await nextFrame();
        const afterForcedEmpty = queryCalls;
        const markerCountAfterForcedEmpty = container.querySelectorAll(
          '.maplibregl-marker[role="button"]',
        ).length;

        forceEmptyFeatureSource = false;
        const beforeIdle = queryCalls;
        instrumentedMap.fire("idle", {});
        await nextFrame();
        const afterIdle = queryCalls;
        const markerCountAfterIdle = container.querySelectorAll(
          '.maplibregl-marker[role="button"]',
        ).length;
        return {
          afterForcedEmpty,
          afterIdle,
          afterRaster,
          afterUnloadedFeatureSource,
          beforeIdle,
          duplicateBadgeCount,
          markerCountAfterForcedEmpty,
          markerCountAfterIdle,
          sourceFeatureCount,
        };
      } finally {
        instrumentedMap.querySourceFeatures = originalQuery;
      }
    }, sourceId);

    expect(calls.afterRaster).toBe(0);
    expect(calls.afterUnloadedFeatureSource).toBe(0);
    expect(calls.afterForcedEmpty).toBe(2);
    expect(calls.markerCountAfterForcedEmpty).toBe(0);
    expect(calls.afterIdle - calls.beforeIdle).toBe(1);
    expect(calls.markerCountAfterIdle).toBe(1);
    expect(calls.sourceFeatureCount).toBeGreaterThan(0);
    expect(calls.duplicateBadgeCount).toBe(0);
  });

  test("route/area geometry — 선·면과 이름 라벨을 지도에 표시", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page, {
      items: [
        makeAdminFeatureMapItem({
          feature_id: "mock-route-1",
          kind: "route",
          name: "Seoul Trail",
          geometry: {
            type: "LineString",
            coordinates: [
              [126.97, 37.56],
              [126.99, 37.58],
            ],
          },
          marker_color: "P-06",
        }),
        makeAdminFeatureMapItem({
          area_square_meters: 1_234_567,
          feature_id: "mock-area-1",
          kind: "area",
          name: "Mock Park Area",
          geometry: {
            type: "Polygon",
            coordinates: [
              [
                [126.96, 37.55],
                [127.0, 37.55],
                [127.0, 37.59],
                [126.96, 37.59],
                [126.96, 37.55],
              ],
            ],
          },
          marker_color: "P-12",
        }),
      ],
    });

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    const kindFilter = page.getByTestId("kind-filter");
    await kindFilter
      .getByRole("button", { name: "경로", exact: true })
      .click();
    await kindFilter.getByRole("button", { name: "구역", exact: true }).click();

    await setMapZoom(page, 14);
    await expect.poll(() => requests.listIncludeGeometry).toContain("true");
    await expect(page.getByText("Seoul Trail")).toBeVisible();
    await expect(page.getByText("Mock Park Area - 1.2 km2")).toBeVisible();

    // 라벨 텍스트만이 아니라 실제 GL 렌더 상태를 단언한다(#502 M5): geometry source가
    // route+area 2개 feature를 보유하고, route-line/area-fill 레이어가 존재하는지
    // map 인스턴스(컨테이너 DOM에 매달린 e2e 훅)로 확인한다.
    const GEOMETRY_SOURCE_ID = "kor-feature-geometries";
    const ROUTE_LINE_LAYER_ID = `${GEOMETRY_SOURCE_ID}-route-line`;
    const AREA_FILL_LAYER_ID = `${GEOMETRY_SOURCE_ID}-area-fill`;

    const evalArgs = {
      sourceId: GEOMETRY_SOURCE_ID,
      routeLayerId: ROUTE_LINE_LAYER_ID,
      areaLayerId: AREA_FILL_LAYER_ID,
    };

    await expect
      .poll(async () =>
        page.evaluate(({ sourceId, routeLayerId, areaLayerId }) => {
          const container = document.querySelector(
            '[data-testid="map-canvas-container"]',
          ) as
            | (HTMLElement & { _maplibreMap?: import("maplibre-gl").Map })
            | null;
          const map = container?._maplibreMap;
          if (!map) return null;
          const source = map.getSource(sourceId) as
            | import("maplibre-gl").GeoJSONSource
            | undefined;
          const serializedData = source?.serialize().data;
          const featureCount =
            typeof serializedData === "object" &&
            serializedData !== null &&
            "features" in serializedData &&
            Array.isArray(serializedData.features)
              ? serializedData.features.length
              : map.querySourceFeatures(sourceId).length;
          return {
            hasRouteLayer: Boolean(map.getLayer(routeLayerId)),
            hasAreaLayer: Boolean(map.getLayer(areaLayerId)),
            sourceLoaded: Boolean(source),
            featureCount,
          };
        }, evalArgs),
      )
      .toEqual({
        hasRouteLayer: true,
        hasAreaLayer: true,
        sourceLoaded: true,
        featureCount: 2,
      });
  });

  test("area geometry — 낮은 줌에서는 centroid marker를 cluster로 표시", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page, {
      items: Array.from({ length: 4 }, (_, index) =>
        makeAdminFeatureMapItem({
          area_square_meters: 1_234_567 + index,
          feature_id: `mock-area-${index + 1}`,
          kind: "area",
          lat: 37.5665 + index * 0.001,
          lon: 126.978 + index * 0.001,
          name: `Mock Park Area ${index + 1}`,
          geometry: {
            type: "Polygon",
            coordinates: [
              [
                [126.96 + index * 0.001, 37.55],
                [127.0 + index * 0.001, 37.55],
                [127.0 + index * 0.001, 37.59],
                [126.96 + index * 0.001, 37.59],
                [126.96 + index * 0.001, 37.55],
              ],
            ],
          },
          marker_color: "P-12",
        }),
      ),
    });

    await page.goto("/features");

    await expect.poll(() => requests.cluster).toBeGreaterThanOrEqual(1);
    await expect(
      page.getByRole("button", { name: /feature 클러스터 4건/ }),
    ).toBeVisible();
    await expect(page.getByText("Mock Park Area 1 - 1.2 km2")).toBeHidden();
  });

  test("키보드 — Tab으로 클러스터에 포커스하고 Enter로 확대한다", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page, {
      items: Array.from({ length: 4 }, (_, index) =>
        makeAdminFeatureMapItem({
          feature_id: `${FEATURE_ID}-${index + 1}`,
          lat: 37.5665 + index * 0.001,
          lon: 126.978 + index * 0.001,
          name: `${MOCK_NAME} ${index + 1}`,
        }),
      ),
    });

    await page.goto("/features");
    // 12 → 15에서 서버 클러스터가 개별 마커로 교체된다.
    await setMapZoom(page, 12, [126.978, 37.5665]);
    await expect.poll(() => requests.cluster).toBeGreaterThanOrEqual(1);
    const cluster = page.getByRole("button", { name: /feature 클러스터 4건/ });
    await expect(cluster).toBeVisible();
    await expect(cluster).toHaveText("4건");
    await expect(cluster).toHaveCSS("width", "44px");
    await expect(cluster).toHaveCSS("height", "44px");

    await tabFromMapCanvas(page);
    await expect(cluster).toBeFocused();
    const zoomBefore = await mapZoom(page);
    expect(Number.isFinite(zoomBefore)).toBe(true);
    await page.keyboard.press("Enter");
    await expect.poll(() => mapZoom(page)).toBeCloseTo(zoomBefore + 3, 1);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);
    await expect(page.getByRole("button", { name: `${MOCK_NAME} 1 (place)` })).toBeVisible();
    await expect(cluster).toHaveCount(0);
    await expect(page.locator("canvas.maplibregl-canvas")).toBeFocused();
  });

  test("묶음을 연 뒤 숨긴 마커와 화면 밖 마커를 빼고 다음 확대에서 다시 센다", async ({ page }) => {
    const center: [number, number] = [126.978, 37.5665];
    const items = Array.from({ length: 3 }, (_, i) =>
      makeAdminFeatureMapItem({
        feature_id: `${FEATURE_ID}-visibility-${i}`,
        name: `가시성 지점 ${i}`,
        lat: center[1],
        lon: center[0] + (i - 1) * 0.002,
      }),
    );
    await mockFeatureRoutes(page, { items });
    await page.goto("/features");
    // 실제 DOM 마커를 유지한 채 두 가지 비노출 상태를 만든다. API 응답 수는 항상 3이다.
    const marker = ".maplibregl-marker[data-feature-id]";
    const hide = await page.addStyleTag({
      content: `
        ${marker}[data-feature-id$="-visibility-0"] { opacity: 0 !important; }
        ${marker}[data-feature-id$="-visibility-2"] { transform: translate(-10000px, 0) !important; }
      `,
    });
    const cluster = page.getByRole("button", { name: /feature 클러스터 3건/ });
    const notice = page.getByRole("status").filter({ hasText: "확대했습니다." });
    const expand = async () => {
      await setMapZoom(page, 12, center);
      await expect(cluster).toBeVisible();
      await cluster.click();
      await expect(page.locator(`${marker}[data-feature-id*="-visibility-"]`)).toHaveCount(3);
      await expect(cluster).toHaveCount(0);
    };
    await expand();
    await expect(notice).toHaveText("확대했습니다. 지점 1개가 보입니다.");
    await hide.evaluate((node) => node.parentNode?.removeChild(node));
    await expand();
    await expect(notice).toHaveText("확대했습니다. 지점 3개가 보입니다.");
  });

  test("행정구역 단건 — 확대 없이 마커로 상세를 열고 포커스를 복원한다", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);
    await page.goto("/features");
    await page.getByTestId("kind-filter").getByRole("button", {
      name: "장소",
      exact: true,
    }).click();
    const cluster = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname.endsWith("/v1/admin/features/in-bounds") &&
        url.searchParams.get("zoom") === "12" &&
        url.searchParams.getAll("kind").includes("place");
    });
    await setMapZoom(page, 12, [126.978, 37.5665]);
    await cluster;
    await expect(page.getByText("1개 지역 · 1건 집계", { exact: true })).toBeVisible();
    const marker = page.getByRole("button", { name: `${MOCK_NAME} (place)` });
    await expect(marker).toBeVisible();
    await tabFromMapCanvas(page);
    await expect(marker).toBeFocused();
    const detail = page.waitForRequest((request) =>
      decodeURIComponent(new URL(request.url()).pathname).endsWith(
        `/v1/admin/features/${FEATURE_ID}`,
      ),
    );
    await page.keyboard.press("Enter");
    await detail;
    const panel = page.getByTestId("feature-detail-panel");
    await expect(panel.getByText(FEATURE_ID)).toBeVisible();
    expect(await mapZoom(page)).toBeCloseTo(12, 1);
    expect(requests.list).toBe(0);
    await page.keyboard.press("Escape");
    await expect(panel).toHaveCount(0);
    await expect(marker).toBeFocused();
  });

  test("키보드 — Tab으로 마커에 포커스하고 Enter로 선택한다", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await setMapZoom(page, 16, [126.978, 37.5665]);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);
    const marker = page.getByRole("button", { name: `${MOCK_NAME} (place)` });
    await expect(marker).toBeVisible();
    await expect(marker).toHaveCSS("width", "33px");
    await expect(marker).toHaveCSS("font-size", "19.5px");

    await tabFromMapCanvas(page);
    await expect(marker).toBeFocused();
    await page.keyboard.press("Enter");
    const panel = page.getByTestId("feature-detail-panel");
    await expect(panel).toBeVisible();
    await expect(panel.getByText(FEATURE_ID)).toBeVisible();
  });

  test("table row 선택 → 지도 탭 상세 패널(marker-click 대체 경로)", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await setMapZoom(page, 14);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);

    // FeatureDetailPanel은 TabsContent value='map' 안에서만 렌더된다 → 테이블에서 선택한 뒤
    // '지도' 탭으로 전환해야 패널이 보인다(이 순서를 그대로 따른다).
    await page.getByRole("tab", { name: "테이블" }).click();
    const table = page.getByRole("table", { name: "이름순 feature" });
    const row = table.getByRole("row", { name: new RegExp(MOCK_NAME) });
    await expect(row).toBeVisible();

    // name 셀의 Link는 stopPropagation이라 row onRowClick을 막는다 → 비-Link 영역(상태 축 셀)을
    // 클릭해 setSelectedFeatureId를 발화시킨다.
    // 상태 축 셀/배지 문구는 `featureStateLabel` 사전(한국어)이다 — T-VN-34C 3축 전환
    // (bffaf6c7)에서 status→lifecycle/publication/quality로 바뀌면서 UI 라벨은
    // `수명: 운영 / 공개: 공개 / 품질: 유효`가 됐는데, 이 spec만 raw enum(active)에 남아
    // 있었다(리디자인 이전 main에서도 같은 이유로 실패). 정본은 UI 사전이다.
    await row.getByRole("cell", { name: /수명: 운영/ }).click();

    // '지도' 탭으로 전환 → 상세 패널 노출. CardDescription에 선택 feature_id(mono) 표시.
    await page.getByRole("tab", { name: "지도" }).click();
    const panel = page.getByTestId("feature-detail-panel");
    await expect(panel).toBeVisible();
    await expectDetailPanelAboveScaleControl(page, "feature-detail-panel");
    await expect(panel.getByText("선택 Feature")).toBeVisible();
    await expect(panel.getByText(FEATURE_ID)).toBeVisible();

    // admin 상세 응답으로 name/badge kind·세 상태 축·category를 렌더한다.
    await expect(
      panel.getByRole("heading", { level: 2, name: MOCK_NAME }),
    ).toBeVisible();
    await expect(
      panel
        .locator('[data-slot="badge"]')
        .filter({ hasText: /^장소$/ })
        .first(),
    ).toBeVisible();
    await expect(
      panel
        .locator('[data-slot="badge"]')
        .filter({ hasText: /^수명: 운영$/ })
        .first(),
    ).toBeVisible();
    await expect(panel.getByRole("link", { name: "상세 열기" })).toBeVisible();
    await expect.poll(() => requests.adminDetail).toBeGreaterThanOrEqual(1);
    const associations = panel.getByTestId("feature-associations");
    await expect(
      associations.getByText("Admin-only map collection"),
    ).toBeVisible();
    await expect(
      associations.getByText("admin-provider").first(),
    ).toBeVisible();
    await associations.getByText("membership 전체 정보").click();
    await expect(
      associations.getByText("admin-map-only-collection"),
    ).toBeVisible();

    // '닫기' → setSelectedFeatureId(null) → 패널 hidden.
    // (NOTE: marker(WebGL canvas) 클릭 기반 선택은 의도적으로 out-of-scope — uncertainties.)
    await panel.getByRole("button", { name: "닫기" }).click();
    await expect(page.getByTestId("feature-detail-panel")).toBeHidden();
  });

  test("admin 상세 실패를 source 없음으로 숨기지 않고 오류로 표시", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page, { adminDetailStatus: 500 });

    await page.goto("/features");
    await setMapZoom(page, 14);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);
    await page.getByRole("tab", { name: "테이블" }).click();
    const row = page
      .getByRole("table", { name: "이름순 feature" })
      .getByRole("row", { name: new RegExp(MOCK_NAME) });
    await row.getByRole("cell", { name: /수명: 운영/ }).click();
    await page.getByRole("tab", { name: "지도" }).click();

    const panel = page.getByTestId("feature-detail-panel");
    await expect(panel.getByText("상세 호출 실패")).toBeVisible();
    await expect(panel).toContainText("HTTP 500");
    await expect(panel.getByText("연결된 큐레이션이 없습니다.")).toHaveCount(0);
  });

  test("price feature — 마커 현재 가격과 우측 price 패널 표시", async ({
    page,
  }) => {
    await page.clock.setFixedTime(new Date("2026-06-26T15:01:00.000Z"));
    const observedToday = "2026-06-26T15:00:00.000Z"; // 6/27 00:00 KST
    const priceSummary = [
      {
        dataset_display_name: "OpiNet 유가",
        dataset_key: "opinet_gas_station",
        known_at: "2026-06-26T06:23:00.000Z",
        observed_at: "2026-06-26T06:18:00.000Z",
        price_domain: "opinet_gas_station",
        product_key: "gasoline",
        product_name: "휘발유",
        provider: "kor-travel-transport",
        provider_dataset_id: 201,
        source_product_key: "B027",
        source_product_name: "휘발유",
        unit: "KRW/L",
        value_number: 1820,
      },
      {
        dataset_display_name: "OpiNet 유가",
        dataset_key: "opinet_gas_station",
        known_at: "2026-06-26T15:05:00.000Z",
        observed_at: observedToday,
        price_domain: "opinet_gas_station",
        product_key: "diesel",
        product_name: "경유",
        provider: "kor-travel-transport",
        provider_dataset_id: 201,
        source_product_key: "D047",
        source_product_name: "경유",
        unit: "KRW/L",
        value_number: 1650,
      },
      {
        dataset_display_name: "OpiNet 유가",
        dataset_key: "opinet_gas_station",
        known_at: "2026-06-26T06:23:00.000Z",
        observed_at: "2026-06-26T06:18:00.000Z",
        price_domain: "opinet_gas_station",
        product_key: "premium_gasoline",
        product_name: "고급휘발유",
        provider: "kor-travel-transport",
        provider_dataset_id: 201,
        source_product_key: "B034",
        source_product_name: "고급휘발유",
        unit: "KRW/L",
        value_number: 2050,
      },
    ];
    const requests = await mockFeatureRoutes(page, {
      adminDetail: makeAdminFeatureDetailResponse({
        kind: "price",
        name: "서울주유소 유가",
      }),
      items: [
        makeAdminFeatureMapItem({
          kind: "price",
          marker_icon: "fuel",
          name: "서울주유소 유가",
          price_summary: priceSummary,
        }),
      ],
      price: {
        data: {
          current: priceSummary,
          feature_id: FEATURE_ID,
          history: priceSummary,
          is_stale: false,
          latest_at: observedToday,
        },
        meta: makeMeta({ request_id: "e2e-feature-price-multi-product" }),
      },
    });

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await page
      .getByTestId("kind-filter")
      .getByRole("button", { name: "가격", exact: true })
      .click();
    await setMapZoom(page, 14, [126.978, 37.5665]);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);

    await expect(page.getByText("휘 1,820")).toBeVisible();
    await expect(page.getByText("경 1,650")).toBeVisible();
    await expect(page.getByText("고 2,050")).toBeVisible();
    const priceMarker = page.getByRole("button", { name: /서울주유소 유가/ });
    await expect(priceMarker).toHaveCSS("width", "36px");
    await expect(priceMarker).toContainText("휘 1,820 · 과거 6/26");
    await expect(priceMarker).toContainText("경 1,650");
    await expect(priceMarker).not.toContainText("경 1,650 · 과거");
    await expect(priceMarker).toContainText("고 2,050 · 과거 6/26");

    await page
      .getByRole("button", { name: /서울주유소 유가.*휘 1,820/ })
      .click();
    const panel = page.getByTestId("feature-detail-panel");
    await expect(panel).toBeVisible();
    await expect.poll(() => requests.price).toBeGreaterThanOrEqual(1);
    await expect(panel.getByTestId("feature-price-panel")).toBeVisible();
    await expect(
      panel
        .getByTestId("feature-price-panel")
        // ADR-088 triple identity 이후 current 줄은 dataset 신원까지 싣는다
        // (`productLabel · datasetLabel · provider/price_domain 값`,
        //  feature-price-panel.tsx). 이 spec만 dataset 조각이 빠진 옛 문구에 남아 있었다.
        .getByText(
          "휘발유 · OpiNet 유가 · opinet_gas_station · #201 · kor-travel-transport/opinet_gas_station 1,820",
          { exact: true },
        ),
    ).toBeVisible();
    await expect(panel.getByText("이력", { exact: true })).toBeVisible();
    const graph = panel.getByRole("img", { name: "가격 이력 그래프" });
    await expect(graph).toBeVisible();
    await expect(graph.locator("circle")).toHaveCount(3);
    await expect(graph.locator("polyline")).toHaveCount(0);
  });

  test("bbox list 5xx → destructive Alert(role=alert) error surface", async ({
    page,
  }) => {
    await mockFeatureRoutes(page, {
      listStatus: 500,
      listErrorBody: "internal error",
    });

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await setMapZoom(page, 14);

    // list 500 → featuresQuery.isError → 헤더 위 variant='destructive' Alert(role=alert).
    // (KNOWN GOTCHA: destructive만 role=alert; default Alert는 role=status.)
    // '지도 호출 실패' 텍스트는 헤더 status Badge에도 나오므로 alert는 filter로 한정한다.
    const errorAlert = page
      .getByRole("alert")
      .filter({ hasText: "feature 호출 실패" });
    await expect(errorAlert).toBeVisible();
    // AlertDescription = error.message(HTTP 500 텍스트 포함).
    await expect(errorAlert).toContainText("HTTP 500");

    // 헤더 status 영역에도 동일 문구가 표기됨을 상태 텍스트 locator로 확인(스모크 idiom).
    await expect(
      page
        .locator(
          "text=/건 표시|feature 로딩 중|지도 로딩 중|feature 호출 실패|클러스터 로딩 중|개 지역/",
        )
        .first(),
    ).toBeVisible();
  });

  test("count=0 — 헤더 '0건 표시' + 테이블 빈 메시지", async ({ page }) => {
    const requests = await mockFeatureRoutes(page, { items: [] });

    await page.goto("/features");
    await expect(page.getByTestId("map-canvas-container")).toBeVisible();
    await setMapZoom(page, 14);
    await expect.poll(() => requests.list).toBeGreaterThanOrEqual(1);

    // list가 items=[]로 200 → 헤더 status Badge가 '0건 표시'(items.length ?? 0).
    await expect(page.getByText("0건 표시").first()).toBeVisible();

    // '테이블' 탭 → DataTable이 emptyMessage='표시할 feature가 없습니다.' 렌더.
    await page.getByRole("tab", { name: "테이블" }).click();
    await expect(
      page.getByRole("table", { name: "이름순 feature" }),
    ).toBeVisible();
    await expect(page.getByText("표시할 feature가 없습니다.")).toBeVisible();
  });

  for (const width of [375, 1440]) {
    test(`${width}px 핵심 필터·지도 접근성과 부가 필터 치수`, async ({ page }) => {
      await page.setViewportSize({ width, height: 1000 });
      await mockFeatureRoutes(page);
      await page.goto("/features");
      const map = page.getByTestId("map-canvas-container");
      await expect(map).toBeVisible();
      await setMapZoom(page, 14, [126.978, 37.5665]);
      await expect(page.locator(".kt-map-readout")).toContainText("1건 표시");
      const box = await map.boundingBox();
      expect(box?.height).toBeGreaterThanOrEqual(698);
      if (width === 375) expect(box?.y).toBeLessThanOrEqual(450);
      // 좁은 화면에서 나란한 두 선택 칸이 서로 겹치지 않는다.
      const travel = await page.getByLabel("여행 자료 필터").boundingBox();
      const source = await page.getByLabel("소스 필터").boundingBox();
      expect(
        travel!.x + travel!.width <= source!.x || travel!.y + travel!.height <= source!.y,
      ).toBe(true);
      await expect(page.getByLabel("수명주기 필터")).toHaveCount(0);
      await page.getByRole("button", { name: "추가 필터", exact: true }).click();
      for (const label of ["수명주기 필터", "공개 상태 필터", "품질 상태 필터"]) {
        await page.getByLabel(label).click({ trial: true });
        await expect(page.getByLabel(label)).toHaveCSS("width", "176px");
        await expect(page.getByLabel(label)).toHaveCSS("height", "30px");
        const rect = await page.getByLabel(label).boundingBox();
        expect(rect?.width).toBeCloseTo(176, 1);
        expect(rect?.height).toBeCloseTo(30, 1);
      }
      await page.keyboard.press("Escape");
      // 닫힌 창은 사라지는 동작이 끝난 뒤 포커스를 여는 버튼에 돌려준다. 그 전에 도움말을 열면 곧바로 닫힌다.
      await expect(page.getByRole("button", { name: "추가 필터", exact: true })).toBeFocused();
      await page.getByRole("button", { name: "도움말: Feature 지도" }).click();
      await expect(page.locator('[data-slot="popover-content"][data-state="open"]')).toContainText("추가 필터에서");
      await page.keyboard.press("Escape");
      expect(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)).toBe(false);
    });
  }

  for (const width of [375, 1440]) {
    test(`${width}px 상세 키보드 진입·Escape·닫기는 원래 포커스로 복귀`, async ({ page }) => {
      await page.setViewportSize({ width, height: 1000 });
      await mockFeatureRoutes(page, {
        adminDetail: makeAdminFeatureDetailResponse({ kind: "price", name: "서울주유소 유가" }),
        items: [makeAdminFeatureMapItem({ kind: "price", marker_icon: "fuel", name: "서울주유소 유가", price_summary: makeFeaturePriceResponse().data.current })],
      });
      await page.goto("/features");
      await setMapZoom(page, 16, [126.978, 37.5665]);
      const marker = page.getByRole("button", { name: /서울주유소 유가/ });
      const panel = page.getByTestId("feature-detail-panel");
      await marker.focus();
      await marker.press("Enter");
      await expect(panel).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(panel).toHaveCount(0);
      await expect(marker).toBeFocused();
      await marker.press("Space");
      await expect(panel).toBeFocused();
      await panel.getByRole("button", { name: "닫기", exact: true }).focus();
      await page.keyboard.press("Enter");
      await expect(panel).toHaveCount(0);
      await expect(marker).toBeFocused();

      await page.getByRole("tab", { name: "테이블", exact: true }).click();
      const row = page.getByRole("row").filter({ hasText: "서울주유소 유가" });
      await row.focus();
      await row.press("Enter");
      const mapTab = page.getByRole("tab", { name: "지도", exact: true });
      await mapTab.focus();
      await mapTab.press("Enter");
      await expect(panel).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(panel).toHaveCount(0);
      await expect(mapTab).toBeFocused();
    });
  }

  test("비공개 운영 상태 축 필터 — retired/suppressed 쿼리와 테이블 축을 함께 반영", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page, {
      items: [
        makeAdminFeatureMapItem({
          lifecycle_state: "retired",
          publication_state: "suppressed",
          quality_state: "valid",
        }),
      ],
    });

    await page.goto("/features");
    await page.getByRole("button", { name: "추가 필터", exact: true }).click();
    await page.getByLabel("수명주기 필터").selectOption("retired");
    await page.getByLabel("공개 상태 필터").selectOption("suppressed");
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "추가 필터 (2)", exact: true })).toBeVisible();
    await setMapZoom(page, 14);

    await expect
      .poll(() => requests.listLifecycleStates.at(-1))
      .toEqual(["retired"]);
    await expect
      .poll(() => requests.listPublicationStates.at(-1))
      .toEqual(["suppressed"]);
    await page.getByRole("tab", { name: "테이블" }).click();
    const row = page
      .getByRole("table", { name: "이름순 feature" })
      .getByRole("row", { name: new RegExp(MOCK_NAME) });
    await expect(row.getByRole("cell", { name: /수명: 종료/ })).toBeVisible();
  });

  test("초기 저zoom bbox fetch 1회 + 기본 kind 필터가 cluster 요청에 적용", async ({
    page,
  }) => {
    const requests = await mockFeatureRoutes(page);

    await page.goto("/features");

    // 기본 zoom 6.5는 clusterMode → admin in-bounds 요청이 최소 1회 발생.
    await expect.poll(() => requests.cluster).toBeGreaterThanOrEqual(1);
    // 기본 kind 필터는 notice(weather는 Map이 제공하지 않는다 — owner 결정 2026-10-01).
    expect(requests.clusterKinds[0]).toEqual(["notice"]);

    const filter = page.getByTestId("kind-filter");
    await expect(
      filter.getByRole("button", { name: "weather", exact: true }),
    ).toHaveCount(0);
    const noticeBtn = filter.getByRole("button", {
      name: "공지",
      exact: true,
    });
    const placeBtn = filter.getByRole("button", { name: "장소", exact: true });
    const reset = filter.getByRole("button", { name: "초기화" });
    await expect(noticeBtn).toHaveAttribute("aria-pressed", "true");
    await expect(placeBtn).toHaveAttribute("aria-pressed", "false");
    await expect(reset).toBeDisabled();

    // 'place' 토글 → activeFeatureKinds 변경 → cluster queryKey 변경.
    await placeBtn.click();
    await expect(placeBtn).toHaveAttribute("aria-pressed", "true");
    await expect
      .poll(() => requests.clusterKinds.at(-1))
      .toEqual(["notice", "place"]);
    await expect(reset).toBeEnabled();

    // '초기화' → 기본 kind(notice) 복원. 동일 byte 쿼리는 react-query 캐시로
    // 새 네트워크 호출이 없을 수 있으므로 UI 상태로 단언한다.
    await reset.click();
    await expect(placeBtn).toHaveAttribute("aria-pressed", "false");
    await expect(noticeBtn).toHaveAttribute("aria-pressed", "true");
    await expect(reset).toBeDisabled();
  });
});
