import { MARKER_PALETTE } from "@kor-travel/ui/map-markers";
import { expect, it } from "vitest";

import { markerPaint, readableTextColor } from "./marker-color";

it("색 번호는 공용 색표의 색과 글자색을 쓴다", () => {
  expect(Object.keys(MARKER_PALETTE)).toHaveLength(16);
  for (const [code, { hex, labelColor }] of Object.entries(MARKER_PALETTE)) {
    expect(markerPaint(code)).toEqual({ color: hex, labelColor });
  }
  // 같은 번호가 PinVi와 같은 색인지 값으로도 고정한다.
  expect(markerPaint("P-01").color.toUpperCase()).toBe("#E53935");
  expect(markerPaint("P-08").color.toUpperCase()).toBe("#1E88E5");
});

it("번호가 아닌 색과 빈 값도 읽을 수 있는 글자색을 고른다", () => {
  expect(markerPaint("#ffee00")).toEqual({ color: "#ffee00", labelColor: "#000000" });
  expect(markerPaint("#101010")).toEqual({ color: "#101010", labelColor: "#ffffff" });
  expect(markerPaint(" var(--compare-a) ")).toEqual({ color: "var(--compare-a)", labelColor: "#ffffff" });
  for (const value of [null, undefined, "", "P-99", "constructor"]) {
    expect(markerPaint(value)).toEqual({ color: "#3b82f6", labelColor: "#000000" });
  }
});

it("검정과 흰색 가운데 대비가 큰 쪽을 고른다", () => {
  expect(readableTextColor("#757575")).toBe("#ffffff");
  expect(readableTextColor("#767676")).toBe("#000000");
});
