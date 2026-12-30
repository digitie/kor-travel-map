import { expect, it } from "vitest";

import { adminFeaturesInBboxQueryKey, adminFeaturesInBoundsPath } from "@/api/features";
import { featureMapKinds, isFeatureMapProvider, travelGroup, travelOptions } from "./travel-map";

for (const clustered of [true, false]) {
  it(`종류 전체 해제와 이전 선택 복원도 지도에서 쓰는 종류만 요청한다 (clustered=${clustered})`, () => {
    const box = { min_lon: 127, max_lon: 128, min_lat: 36, max_lat: 37, zoom: clustered ? 10 : 15 };
    const kinds = featureMapKinds(new Set());
    const url = new URL(adminFeaturesInBoundsPath({ ...box, kinds }, { clustered }), "http://localhost");
    expect(url.searchParams.getAll("kind")).toEqual(["place", "event", "notice", "route"]);
    expect(featureMapKinds(new Set(["price", "area", "weather"]))).toEqual(kinds);
    expect(featureMapKinds(new Set(["notice", "price", "place"]))).toEqual(["notice", "place"]);
    expect(adminFeaturesInBboxQueryKey({ ...box, kinds }, { clustered }))
      .not.toEqual(adminFeaturesInBboxQueryKey(box, { clustered }));
  });

  it(`두루누비와 으뜸촌을 URL과 캐시 키에서 구분한다 (clustered=${clustered})`, () => {
    const box = { min_lon: 127, max_lon: 128, min_lat: 36, max_lat: 37, zoom: clustered ? 10 : 15 };
    expect(Object.keys(travelOptions)).toEqual(["두루누비", "으뜸촌"]);
    const params = { ...box, ...travelOptions["두루누비"] };
    const path = adminFeaturesInBoundsPath(params, { clustered });
    expect(path).toContain("geometry_source=tourapi_durunubi_gpx");
    expect(path).toContain("dataset_id=15101974");
    expect(adminFeaturesInBoundsPath({ ...box, ...travelOptions["으뜸촌"] }, { clustered }))
      .toContain("travel_place=eutteum");
    const keys = Object.values(travelOptions).map((option) =>
      JSON.stringify(adminFeaturesInBboxQueryKey({ ...box, ...option }, { clustered })),
    );
    expect(new Set(keys).size).toBe(keys.length);
  });
}

it("여행 묶음은 길 이름·ID와 으뜸촌만 사용한다", () => {
  expect(travelGroup({ route_name: "해파랑길", route_idx: "A" })).toBe("해파랑길 · A");
  expect(travelGroup({ route_idx: "B" })).toBe("B");
  const legacy = { mountain_name: "가리산", facility_type: "service_area", is_eutteum: false };
  expect(travelGroup(legacy)).toBeNull();
  expect(travelGroup({ ...legacy, is_eutteum: true })).toBe("으뜸촌");
  expect(travelGroup({})).toBeNull();
});

it("이관한 소스는 빼고 국립공원 문화자원과 다른 소스는 유지한다", () => {
  const providers = [
    "kor-travel-transport", "kor-travel-weather", "kor-travel-forest", "python-krmount-api",
    "python-krforest-api", "python-kma-api", "python-knps-api", "manual",
  ];
  expect(providers.filter(isFeatureMapProvider)).toEqual(["python-knps-api", "manual"]);
});
