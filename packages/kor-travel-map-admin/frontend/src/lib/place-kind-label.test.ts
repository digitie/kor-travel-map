import { describe, expect, it } from "vitest";

import { placeKindLabel } from "./place-kind-label";

describe("placeKindLabel", () => {
  it("수집한 종류와 손으로 고르는 종류를 한글로 보인다", () => {
    expect(placeKindLabel("lodging_tourist_hotel")).toBe("관광호텔");
    expect(placeKindLabel("restaurant")).toBe("음식점");
  });

  it("모르는 값은 그대로 보인다", () => {
    expect(placeKindLabel("new_kind")).toBe("new_kind");
    expect(placeKindLabel("constructor")).toBe("constructor");
    expect(placeKindLabel("")).toBe("");
  });
});
