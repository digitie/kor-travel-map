// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app
/**
 * 표시용 포맷(design.md §Copy) — 공용 `@kor-travel/ui/admin-format`을 그대로 쓴다.
 *
 * - 빈 값 글리프는 `NULL_GLYPH`(U+2014 em dash) 하나만 쓴다 — `-`(hyphen) 금지.
 * - `formatCount`는 미지 값(null/undefined/NaN/무한대) 또는 loading 중에 `—`를 돌려준다(가짜 0 금지, M36).
 * - `formatDateTime`은 ISO 문자열과 epoch **초**를 받아 Asia/Seoul로 표기한다(서버·브라우저 렌더 일치).
 *   밀리초로 보이는 큰 숫자는 `—`다.
 * - `shortId`의 말줄임은 ASCII `...`다(e2e/consistency-drilldown.spec.ts 계약).
 */
export {
  NULL_GLYPH,
  formatCount,
  formatDateTime,
  shortId,
  type FormatCountOptions,
} from "@kor-travel/ui/admin-format";
