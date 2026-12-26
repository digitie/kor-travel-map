import {
  KNOWN_MAKI_NAMES,
  resolveMarkerLabel,
} from "@kor-travel-map/map-marker-react";
import { MARKER_PALETTE } from "@kor-travel/ui/map-markers";
import type { CSSProperties } from "react";

import { markerPaint } from "./marker-color";

export const FEATURE_KIND_OPTIONS = [
  { value: "place", label: "장소" },
  { value: "event", label: "행사" },
] as const;

export const EVENT_STATUS_OPTIONS = [
  { value: "", label: "선택 안 함" },
  { value: "scheduled", label: "예정" },
  { value: "ongoing", label: "진행 중" },
  { value: "ended", label: "종료" },
  { value: "unknown", label: "알 수 없음" },
] as const;

export const PLACE_KIND_OPTIONS = [
  { value: "", label: "선택 안 함" },
  { value: "place", label: "일반 장소" },
  { value: "tourist_attraction", label: "관광지" },
  { value: "restaurant", label: "음식점" },
  { value: "cafe", label: "카페" },
  { value: "lodging", label: "숙박" },
  { value: "hotel", label: "호텔" },
  { value: "museum", label: "박물관/미술관" },
  { value: "park", label: "공원" },
  { value: "festival_venue", label: "행사 장소" },
  { value: "heritage", label: "문화유산" },
  { value: "beach", label: "해수욕장" },
  { value: "trail", label: "둘레길/트레킹" },
  { value: "rest_area", label: "휴게소" },
  { value: "drowsy_shelter", label: "졸음쉼터" },
  { value: "geosite", label: "지질명소" },
  { value: "river_museum", label: "강문화관" },
  { value: "visiting_brewery", label: "찾아가는 양조장" },
  { value: "gas_station", label: "주유소" },
  { value: "parking", label: "주차장" },
  { value: "hospital", label: "병원" },
  { value: "pharmacy", label: "약국" },
  { value: "toilet", label: "화장실" },
  { value: "offline_upload", label: "오프라인 업로드" },
  { value: "unknown", label: "알 수 없음" },
] as const;

export const MARKER_ICON_OPTIONS = [...KNOWN_MAKI_NAMES].sort((left, right) =>
  left.localeCompare(right),
);

export const MARKER_COLOR_OPTIONS = Object.entries(MARKER_PALETTE).map(
  ([code, { hex, labelColor, name }]) => ({
    code,
    hex,
    labelColor,
    label: `${name} · ${code} · ${hex}`,
  }),
);

export function withCurrentOption(
  options: readonly { value: string; label: string }[],
  value: string,
  fallbackLabel = "현재 값",
  currentLabel: (value: string) => string = (current) => current,
) {
  const current = value.trim();
  if (current.length === 0 || options.some((option) => option.value === current)) {
    return options;
  }
  return [{ value: current, label: `${fallbackLabel}: ${currentLabel(current)}` }, ...options];
}

export function markerIconLabel(value: string): string {
  return `${resolveMarkerLabel(value)} · ${value}`;
}

export function markerColorSelectStyle(markerColor: string): CSSProperties {
  const { color, labelColor } = markerPaint(markerColor);
  return { backgroundColor: color, color: labelColor };
}
