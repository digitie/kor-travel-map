import { expect, it } from "vitest";

import { adminFeaturesInBboxQueryKey, adminFeaturesInBoundsPath } from "@/api/features";
import { travelGroup, travelOptions, travelPlaceLabel } from "./travel-map";

for (const clustered of [true, false]) {
  it(`여행 필터를 URL과 캐시 키에 반영한다 (clustered=${clustered})`, () => {
    const box = { min_lon: 127, max_lon: 128, min_lat: 36, max_lat: 37, zoom: 14 };
    const params = { ...box, ...travelOptions["두루누비"] };
    const path = adminFeaturesInBoundsPath(params, { clustered });
    expect(path).toContain("geometry_source=tourapi_durunubi_gpx");
    expect(path).toContain("dataset_id=15101974");
    expect(adminFeaturesInBoundsPath({ ...box, ...travelOptions["졸음쉼터"] }, { clustered }))
      .toContain("travel_place=rest_area");
    const keys = Object.values(travelOptions).map((option) =>
      JSON.stringify(adminFeaturesInBboxQueryKey({ ...box, ...option }, { clustered })),
    );
    expect(new Set(keys).size).toBe(keys.length);
  });
}

it("길 이름이 같아도 상위 길 ID를 구별한다", () => {
  expect(travelGroup({ route_name: "해파랑길", route_idx: "A" })).toBe("해파랑길 · A");
  expect(travelGroup({ route_idx: "B" })).toBe("B");
  expect(travelGroup({ mountain_name: "가리산" })).toBe("가리산");
  expect(travelGroup({})).toBeNull();
});

it("휴게소, 졸음쉼터, 으뜸촌은 명시된 속성만 사용한다", () => {
  expect(travelPlaceLabel("service_area", false)).toBe("휴게소");
  expect(travelPlaceLabel("rest_area", false)).toBe("졸음쉼터");
  expect(travelPlaceLabel(null, true)).toBe("으뜸촌");
  expect(travelPlaceLabel(null, "false")).toBeNull();
});
