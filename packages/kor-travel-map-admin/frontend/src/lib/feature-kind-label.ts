import type { FeatureKind } from "../api/features";

/** Feature 종류 enum → 한글 라벨. 화면은 enum 값을 그대로 보이지 않는다(design.md §Copy). */
const LABELS: Readonly<Record<FeatureKind, string>> = {
  place: "장소",
  event: "행사",
  notice: "공지",
  price: "가격",
  route: "경로",
  area: "구역",
};

/** 모르는 값은 숨기지 않고 받은 그대로 보인다. */
export function featureKindLabel(kind: string): string {
  return LABELS[kind as FeatureKind] ?? kind;
}
