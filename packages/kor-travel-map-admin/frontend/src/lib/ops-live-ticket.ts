// 운영 WS 1회용 ticket(`kt1.`) 발급 정책 — common ops console 설계 §5.2(ADR-022).
// 형식·서명은 `@kor-travel/ui/ops-ticket`(common TS 발급기)이 정한다. Map은 aud·scope·비밀·속도 제한만 정한다.
// 비밀은 BFF와 API가 공유한다(`KT_OPS_LIVE_TICKET_SECRET`, 32바이트 이상 — Manager가 앱마다 두 컨테이너에 주입) —
// 브라우저 번들에 넣지 않는다.

/** API `kortravelmap.api.routers.ops_live.MAP_LIVE_AUDIENCE`와 같은 값이어야 한다. */
export const MAP_OPS_LIVE_AUDIENCE = "map-ops-live";
/** 관리자와 운영자가 같은 읽기 범위를 쓴다. API의 관리 화면 scope 집합과 같다(설계 §10.1). */
export const MAP_ADMIN_OPS_SCOPES = ["ops:logs", "ops:metrics", "ops:read"] as const;
export const OPS_LIVE_SECRET_MIN_BYTES = 32;
/** 주체당 분당 발급 상한(설계 §5.8). */
export const OPS_LIVE_TICKET_PER_MINUTE = 10;

/** 자리표시 비밀로 흔한 낱말 — API `settings._OPS_LIVE_SECRET_PLACEHOLDERS`와 같은 목록이다. */
const PLACEHOLDER_WORDS = ["changeme", "change_me", "change-me", "placeholder", "example", "dummy"];

/**
 * ticket 비밀의 형태 — 32바이트 이상, 앞뒤 공백 없음, 자리표시·반복 문자가 아니다. API 검증기와 같은 규칙이다
 * (한쪽만 받아들이면 ticket이 모두 4401이 된다). 관리자 proxy 비밀 등 다른 비밀로 대신하지 않는다.
 */
export function opsLiveTicketSecretIsUsable(value: string): boolean {
  if (value !== value.trim()) return false;
  if (new TextEncoder().encode(value).length < OPS_LIVE_SECRET_MIN_BYTES) return false;
  const lowered = value.toLowerCase();
  if (PLACEHOLDER_WORDS.some((word) => lowered.includes(word))) return false;
  return new Set(value).size >= 8;
}

export function opsLiveTicketSecret(
  env: Record<string, string | undefined> = process.env,
): string | null {
  const value = env.KT_OPS_LIVE_TICKET_SECRET;
  return value && opsLiveTicketSecretIsUsable(value) ? value : null;
}

/** 프로세스 안 슬라이딩 창. BFF가 여러 프로세스면 상한도 프로세스마다다(받아들인다 — 우회해도 ticket은 30초·1회용). */
export class TicketRateLimiter {
  private readonly windows = new Map<string, number[]>();

  constructor(
    private readonly limit = OPS_LIVE_TICKET_PER_MINUTE,
    private readonly windowMs = 60_000,
  ) {}

  allow(subject: string, nowMs = Date.now()): boolean {
    const recent = (this.windows.get(subject) ?? []).filter((at) => nowMs - at < this.windowMs);
    if (recent.length >= this.limit) {
      this.windows.set(subject, recent);
      return false;
    }
    recent.push(nowMs);
    this.windows.set(subject, recent);
    return true;
  }
}

/**
 * ticket `sub` — 한 계정을 여러 기기에서 쓰므로 사용자 이름만 쓰면 API의 주체당 연결 상한(5)과 발급 상한(분당 10)이 모든
 * 탭·브라우저에 걸린 전역 상한이 된다. 그래서 로그인 세션마다 다른 불투명 접미사(세션 쿠키의 SHA-256 앞 16자)를
 * 붙인다. 쿠키 원문은 싣지 않는다.
 */
export async function opsLiveSubject(username: string, sessionCookie: string | undefined): Promise<string> {
  if (!sessionCookie) return username;
  const digest = new Uint8Array(
    await crypto.subtle.digest("SHA-256", new TextEncoder().encode(sessionCookie)),
  );
  const hex = Array.from(digest.slice(0, 8), (byte) => byte.toString(16).padStart(2, "0")).join("");
  return `${username}#${hex}`;
}
