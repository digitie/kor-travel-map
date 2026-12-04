/**
 * `@kor-travel-map/user-client` — kor-travel-map **user-facing** OpenAPI 타입 (T-210e).
 *
 * `packages/kor-travel-map-api/openapi.user.json`(기계 정본, ADR-048/T-216g)에서
 * `openapi-typescript`로 생성한 `./types.ts`를 named alias와 함께 노출한다.
 * 런타임 코드는 없다 — HTTP client는 소비자 소유다. prose 계약은
 * `docs/architecture/rest-api.md` + `docs/architecture/rest-api.md`.
 *
 * 소비 방법(downstream frontend):
 * 1. **vendoring** — `src/types.ts`(+본 파일)를 복사해 pin. drift는 본 repo CI
 *    (`gen:types:check`)가 spec과 산출물을 고정하므로 commit hash 기준으로 안전.
 * 2. **자체 codegen** — 같은 `openapi.user.json`을 같은 openapi-typescript 버전으로
 *    생성. 본 패키지는 그 결과가 본 파일의 표면 단언과 호환됨을 CI에서 보증한다.
 */

import type { components, paths } from "./types";

export type { components, operations, paths } from "./types";

// ── named alias — 소비자가 components["schemas"][...]를 직접 쓰지 않게 ──

type Schemas = components["schemas"];

export type Meta = Schemas["Meta"];
export type PageMeta = Schemas["PageMeta"];
export type ClusterMeta = Schemas["ClusterMeta"];
// in-bounds 선택자 echo(ADR-134) — 선택자를 보낸 요청에서만 meta에 있다.
export type FeatureMatchMeta = Schemas["FeatureMatchMeta"];

export type FeatureSummary = Schemas["FeatureSummary"];
export type FeatureDetail = Schemas["FeatureDetailResponse"];
export type FeatureDetailEnvelope = Schemas["FeatureDetailEnvelopeResponse"];
export type ClusterSummary = Schemas["ClusterSummary"];
export type FeaturesInBoundsResponse = Schemas["FeaturesInBoundsResponse"];
export type FeatureSearchResponse = Schemas["FeatureSearchResponse"];
export type FeaturesNearbyResponse = Schemas["FeaturesNearbyResponse"];
export type FeaturesNearbyByTargetResponse =
  Schemas["FeaturesNearbyByTargetResponse"];
export type NearbyFeatureSummary = Schemas["NearbyFeatureSummary"];
export type CategoriesResponse = Schemas["CategoriesResponse"];
export type CategorySummary = Schemas["CategorySummary"];
// 장소 속성(ADR-121) — catalog와 상세의 속성 view. 목록 item은 `attribute_codes`만 싣는다.
export type PlaceAttributesResponse = Schemas["PlaceAttributesResponse"];
export type PlaceAttributeSummary = Schemas["PlaceAttributeSummary"];
export type FeatureAttributeView = Schemas["FeatureAttributeView"];
// ADR-126 place 방문 안내(이용시간·휴무·주차·요금·이미지·무장애·해수욕장).
export type PlaceVisitorInfo = Schemas["PlaceVisitorInfo"];
export type PlaceImage = Schemas["PlaceImage"];
export type ContentLicense = Schemas["ContentLicense"];
// ADR-126 개정(2026-11-29): 공공누리 유형 미확인 이미지(국가유산, 내부 테스트 단계 한정).
export type UnverifiedPlaceImage = Schemas["UnverifiedPlaceImage"];
export type PlaceFee = Schemas["PlaceFee"];
export type AccessibilityNote = Schemas["AccessibilityNote"];
// 2026-11-29 — 묶음별 받은 날·낡음(TourAPI 상세). 잘린 칸은 `PlaceVisitorInfo.truncated_fields`.
export type VisitorInfoFreshness = Schemas["VisitorInfoFreshness"];
// ADR-131·ADR-133 보조 안내 — `source` 판별 union. 모르는 `source`·`license.kind`의 항목은 그 항목만
// 표시하지 않는다. 위키백과는 CC BY-SA 4.0(공공누리 아님) — 출처 문구·보여 준 판(`revision_url`)·
// 라이선스 링크를 함께 보인다.
export type WikipediaVisitorSupplement = Schemas["WikipediaVisitorSupplement"];
export type ProviderVisitorSupplement = Schemas["ProviderVisitorSupplement"];
export type PlaceVisitorSupplement = NonNullable<
  FeatureDetail["visitor_info_supplements"]
>[number];
export type TextContentLicense = Schemas["TextContentLicense"];
// ADR-129 해수욕장 안내(해양수산부 — `PlaceVisitorInfo.beach`, source `mof_beach`).
export type BeachProfile = Schemas["BeachProfile"];
// transport 기준정보 place(공항·철도역·항구)의 kor-travel-transport 조회 키 — `kind` 판별 union.
// 키는 transport 원래 형식이다(역 `identity_key`는 `|` 유지 — Map 자연키 `::` 형식이 아니다).
export type AirportTransportRef = Schemas["AirportTransportRef"];
export type RailStationTransportRef = Schemas["RailStationTransportRef"];
export type RailStationLineRef = Schemas["RailStationLineRef"];
export type FerryPortTransportRef = Schemas["FerryPortTransportRef"];
// 고속도로 휴게소(ADR-136) — transport 휴게소 키와 Map 휴게소 상태 id(`/v1/service/transport/rest-areas/{id}`).
export type RestAreaTransportRef = Schemas["RestAreaTransportRef"];
// 주유소(2026-12-05) — 오피넷 uni_id와 Map 주유소 상태 id(`/v1/service/transport/fuel-stations/{id}`).
export type FuelStationTransportRef = Schemas["FuelStationTransportRef"];
export type PlaceTransportRef = NonNullable<FeatureDetail["transport_ref"]>;
export type ProviderLastSyncResponse = Schemas["ProviderLastSyncResponse"];
export type ProvidersFreshnessResponse = Schemas["ProvidersFreshnessResponse"];
export type BeachPublicView = Schemas["BeachPublicView"];
export type FestivalPublicView = Schemas["FestivalPublicView"];
export type PublicBeachListResponse = Schemas["PublicBeachListResponse"];
export type PublicFestivalMonthlyResponse =
  Schemas["PublicFestivalMonthlyResponse"];
export type PublicMapMarkerLayerResponse =
  Schemas["PublicMapMarkerLayerResponse"];

// ── 컴파일 타임 표면 단언 (codegen 호환성 게이트) ──
// ADR-048 계약 불변식이 spec 변경으로 깨지면 본 패키지 tsc가 먼저 실패한다.
// (예: batch found→items 회귀, meta.page 제거, lon/lat 중첩화, 경로 rename)

type _Assert<T extends true> = T;
// 비-distributive — union K의 **모든** 멤버가 keyof T여야 true.
// 실패 시 never가 아니라 false를 반환해야 _Assert 제약이 실제로 깨진다
// (never는 bottom type이라 `extends true`를 통과해 단언이 무력화된다).
type _Has<T, K> = [K] extends [keyof T] ? true : false;

// pagination은 meta.page (data.next_cursor 폐기, ADR-048 #2/#12).
type _MetaHasPage = _Assert<_Has<Meta, "page">>;
type _PageHasNextCursor = _Assert<
  _Has<NonNullable<Meta["page"]>, "next_cursor" | "page_size" | "total">
>;
// 좌표는 평면 lon/lat (중첩 coord{} 아님, ADR-048 #10).
type _SummaryHasFlatLonLat = _Assert<_Has<FeatureSummary, "lon" | "lat">>;
// 장소 속성 코드는 목록·검색·주변 item에 평면 배열로 실린다(ADR-121 §7.2).
type _SummaryHasAttributeCodes = _Assert<
  _Has<FeatureSummary, "attribute_codes">
>;
type _NearbyHasAttributeCodes = _Assert<
  _Has<NearbyFeatureSummary, "attribute_codes">
>;
// in-bounds payload = clusters/items만, granularity는 meta.cluster(#12).
type _InBoundsPayload = _Assert<
  _Has<FeaturesInBoundsResponse["data"], "clusters" | "items">
>;
type _MetaHasCluster = _Assert<_Has<Meta, "cluster">>;
type _MetaHasFeatureMatch = _Assert<_Has<Meta, "feature_match">>;
// 공개 상세의 transport 조회 키 — 역은 노선마다 transport identity key를 싣는다.
type _DetailHasTransportRef = _Assert<_Has<FeatureDetail, "transport_ref">>;
type _RailLineHasIdentityKey = _Assert<
  _Has<RailStationLineRef, "identity_key" | "source" | "line_name">
>;
// /v1 경로 표면 — clean cut(ADR-048 #1). rename 시 컴파일 실패.
type _PathsStable = _Assert<
  _Has<
    paths,
    | "/v1/features"
    | "/v1/features/in-bounds"
    | "/v1/features/search"
    | "/v1/features/nearby"
    | "/v1/features/{feature_id}"
    | "/v1/features/{feature_id}/contained-features"
    | "/v1/features/containing-areas"
    | "/v1/features/{feature_id}/containing-areas"
    | "/v1/public/beaches"
    | "/v1/public/beaches/map-markers"
    | "/v1/public/beaches/{feature_id}"
    | "/v1/public/festivals/monthly"
    | "/v1/public/festivals/map-markers"
    | "/v1/public/festivals/{feature_id}"
    | "/v1/categories"
    | "/v1/place-attributes"
    | "/v1/providers"
    | "/v1/providers/{provider}/last-sync"
    | "/health"
    | "/version"
  >
>;

// weather 표면은 Map에서 제거됐다(owner 결정 2026-10-01) — `/weather` 경로가
// 다시 생기면 컴파일 실패.
type _NoWeatherPaths = _Assert<
  [Extract<keyof paths, `${string}/weather${string}`>] extends [never]
    ? true
    : false
>;

// noUnusedLocals 회피용 도달 불가 참조 (타입 단언만 목적).
export type _SurfaceAssertions = [
  _MetaHasPage,
  _PageHasNextCursor,
  _SummaryHasFlatLonLat,
  _SummaryHasAttributeCodes,
  _NearbyHasAttributeCodes,
  _InBoundsPayload,
  _MetaHasCluster,
  _MetaHasFeatureMatch,
  _DetailHasTransportRef,
  _RailLineHasIdentityKey,
  _PathsStable,
  _NoWeatherPaths,
];
