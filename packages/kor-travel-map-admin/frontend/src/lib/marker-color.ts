import { MARKER_PALETTE, type MarkerColor } from "@kor-travel/ui/map-markers";

/** `marker_color`가 없거나 모르는 번호일 때의 색. */
const DEFAULT_MARKER_COLOR = "#3b82f6";

const PALETTE: ReadonlyMap<string, MarkerColor> = new Map(Object.entries(MARKER_PALETTE));

/** 마커 배경색과 그 위에 얹는 글자색. */
export type MarkerPaint = { color: string; labelColor: string };

/** 글자색을 따로 정하지 않은 배경에서 검정과 흰색 중 대비가 큰 쪽을 고른다(WCAG 상대 휘도). */
export function readableTextColor(hexColor: string): "#000000" | "#ffffff" {
  const normalized = hexColor.replace(/^#/, "");
  if (!/^[\da-f]{6}$/i.test(normalized)) return "#000000";
  const channel = (offset: number) => {
    const c = Number.parseInt(normalized.slice(offset, offset + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  const luminance = 0.2126 * channel(0) + 0.7152 * channel(2) + 0.0722 * channel(4);
  return (luminance + 0.05) / 0.05 >= 1.05 / (luminance + 0.05) ? "#000000" : "#ffffff";
}

/**
 * `marker_color`(색 번호 `P-01`~`P-16` 또는 `#rrggbb`)를 화면의 색으로 바꾼다. 번호의 색과 글자색은
 * 공용 색표가 정한다. 화면 코드가 넘기는 `var(--…)`는 브라우저가 풀도록 그대로 두고 글자는 흰색이다.
 * 지도 도형(WebGL)은 CSS 변수를 읽지 못하므로 서버가 준 번호나 hex만 쓴다.
 */
export function markerPaint(markerColor: string | null | undefined): MarkerPaint {
  const value = markerColor?.trim() ?? "";
  if (value.startsWith("var(")) return { color: value, labelColor: "#ffffff" };
  const shared = PALETTE.get(value);
  if (shared) return { color: shared.hex, labelColor: shared.labelColor };
  const color = value.startsWith("#") ? value : DEFAULT_MARKER_COLOR;
  return { color, labelColor: readableTextColor(color) };
}
