import type { AdminFeatureMapItem, AdminFeaturesInBoundsParams } from "@/api/features";

type TravelFilter = Pick<AdminFeaturesInBoundsParams, "geometrySource" | "datasetId" | "travelPlace">;

export const travelOptions: Record<string, TravelFilter> = {
  "두루누비": { geometrySource: "tourapi_durunubi_gpx", datasetId: "15101974" },
  "휴게소": { travelPlace: "service_area" },
  "졸음쉼터": { travelPlace: "rest_area" },
  "으뜸촌": { travelPlace: "eutteum" },
};

export function travelPlaceLabel(type: unknown, awarded: unknown) {
  if (type === "service_area") return "휴게소";
  if (type === "rest_area") return "졸음쉼터";
  return awarded === true ? "으뜸촌" : null;
}

type TravelItem = Pick<AdminFeatureMapItem,
  "route_name" | "route_idx" | "mountain_name" | "facility_type" | "is_eutteum"
>;

export function travelGroup(item: TravelItem) {
  return [item.route_name, item.route_idx].filter(Boolean).join(" · ") ||
    item.mountain_name || travelPlaceLabel(item.facility_type, item.is_eutteum);
}
