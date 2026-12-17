/**
 * VWorld 키 판정과 키 없는 배경은 공용 `@kor-travel/ui/vworld-key`가 맡는다.
 * 공용 판정은 이관 전 Map(빈 값·`CHANGE_ME`)보다 엄격하다 — 영숫자·`-`·`_` 밖의 문자와
 * 자리표시자(`your_*_here`·`change-me` 등)도 키 없음으로 보고 회색 배경을 쓴다.
 * URL·스타일 규칙은 upstream `vworld-map-web`에 위임한다.
 */
export { isVWorldApiKeyConfigured, keylessMapStyle } from "@kor-travel/ui/vworld-key";
export {
  getVWorldTileUrl,
  getVWorldMaxZoom,
  redactVWorldUrl,
} from "vworld-map-web";
export type { VWorldLayerType } from "vworld-map-web";
