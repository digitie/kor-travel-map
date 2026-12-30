import type { AdminFeatureMapItem, AdminFeaturesInBoundsParams, FeatureKind } from "@/api/features";

// ADR-137~139. 전체 관리 목록과 달리 지도는 현재 표시하는 종류만 요청한다.
// 종류를 전부 끈 경우에도 kind를 생략하면 과거 자료가 집계에 섞인다.
export const FEATURE_MAP_KINDS = ["place", "event", "notice", "route"] as const satisfies readonly FeatureKind[];

export function isFeatureMapKind(kind: string): kind is (typeof FEATURE_MAP_KINDS)[number] {
  return FEATURE_MAP_KINDS.some(value => value === kind);
}

export function featureMapKinds(active: ReadonlySet<string>) {
  const selected = Array.from(active).filter(isFeatureMapKind);
  return selected.length ? selected : [...FEATURE_MAP_KINDS];
}

// 운영 카탈로그와 원천 이력은 보존한다. 문화자원을 공급하는 python-knps-api도 계속 쓴다.
const retiredMapProviders = new Set([
  "kor-travel-transport", "kor-travel-forest", "kor-travel-weather",
  "python-krforest-api", "python-krmount-api", "python-kma-api",
]);

export function isFeatureMapProvider(provider: string) {
  return !retiredMapProviders.has(provider);
}

type TravelFilter = Pick<AdminFeaturesInBoundsParams, "geometrySource" | "datasetId" | "travelPlace">;

export const travelOptions: Record<string, TravelFilter> = {
  "두루누비": { geometrySource: "tourapi_durunubi_gpx", datasetId: "15101974" },
  "으뜸촌": { travelPlace: "eutteum" },
};

type TravelItem = Pick<AdminFeatureMapItem, "route_name" | "route_idx" | "is_eutteum">;

export function travelGroup(item: TravelItem) {
  return [item.route_name, item.route_idx].filter(Boolean).join(" · ") ||
    (item.is_eutteum === true ? "으뜸촌" : null);
}
