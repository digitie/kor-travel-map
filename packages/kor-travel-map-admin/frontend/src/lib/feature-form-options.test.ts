import { expect, it } from "vitest";

import { MARKER_COLOR_OPTIONS, markerColorSelectStyle } from "./feature-form-options";

const luminance = (hex: string) =>
  [0.2126, 0.7152, 0.0722].reduce((sum, weight, index) => {
    const value = Number.parseInt(hex.slice(1 + index * 2, 3 + index * 2), 16) / 255;
    return sum + weight * (value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
  }, 0);

it("모든 표식의 배경을 유지하며 일반 글자 대비 4.5 이상을 보장한다", () => {
  expect(MARKER_COLOR_OPTIONS).toHaveLength(16);
  for (const { code, hex, labelColor } of MARKER_COLOR_OPTIONS) {
    expect(markerColorSelectStyle(code)).toEqual({ backgroundColor: hex, color: labelColor });
    const [light, dark] = [luminance(hex), luminance(labelColor)].sort((a, b) => b - a);
    expect((light + 0.05) / (dark + 0.05), code).toBeGreaterThanOrEqual(4.5);
  }
});

it("색 이름은 공용 색표를 따른다", () => {
  expect(MARKER_COLOR_OPTIONS[0].label).toMatch(/^빨강 · P-01 · #E53935$/i);
  expect(MARKER_COLOR_OPTIONS[12].label).toMatch(/^회색 · P-13 · #757575$/i);
});
