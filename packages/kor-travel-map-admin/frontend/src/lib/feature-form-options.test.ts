import { expect, it } from "vitest";
import { MARKER_COLOR_OPTIONS, markerColorSelectStyle, readableTextColor } from "./feature-form-options";

it("모든 표식의 배경을 유지하며 일반 글자 대비 4.5 이상을 보장한다", () => {
  expect(MARKER_COLOR_OPTIONS).toHaveLength(16);
  for (const { code, hex } of MARKER_COLOR_OPTIONS) {
    const { backgroundColor, color } = markerColorSelectStyle(code);
    expect(backgroundColor).toBe(hex);
    const weights = [0.2126, 0.7152, 0.0722];
    const y = weights.reduce((sum, weight, index) => {
      const value = Number.parseInt(hex.slice(1 + index * 2, 3 + index * 2), 16) / 255;
      return sum + weight * (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    }, 0);
    expect(["#000000", "#ffffff"]).toContain(color);
    expect(color === "#000000" ? (y + 0.05) / 0.05 : 1.05 / (y + 0.05), code).toBeGreaterThanOrEqual(4.5);
  }
  expect(readableTextColor("#757575")).toBe("#ffffff");
  expect(readableTextColor("#767676")).toBe("#000000");
});
