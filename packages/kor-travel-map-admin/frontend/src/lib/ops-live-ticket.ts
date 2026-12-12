// 운영 WS 1회용 ticket(`kt1.`) 발급 정책 — common ops console 설계 §5.2(ADR-022).
// 형식·서명은 `@kor-travel/ui/ops-ticket`(common TS 발급기)이 정한다. Map은 aud·scope·비밀·속도 제한만 정한다.
// 비밀은 BFF와 API가 공유한다(`KT_OPS_LIVE_TICKET_SECRET`, 32바이트 이상 — Manager가 앱마다 두 컨테이너에 주입) —
// 브라우저 번들에 넣지 않는다.

/** API `kortravelmap.api.routers.ops_live.MAP_LIVE_AUDIENCE`와 같은 값이어야 한다. */
export const MAP_OPS_LIVE_AUDIENCE = "map-ops-live";
/** 관리자 세션 = 운영자(Map 역할 정책). API의 관리자 scope 집합과 같다(설계 §10.1). */
export const MAP_ADMIN_OPS_SCOPES = ["ops:logs", "ops:metrics", "ops:read"] as const;
export const OPS_LIVE_SECRET_MIN_BYTES = 32;
/** 주체당 분당 발급 상한(설계 §5.8). */
export const OPS_LIVE_TICKET_PER_MINUTE = 10;

export function opsLiveTicketSecret(
  env: Record<string, string | undefined> = process.env,
): string | null {
  const value = env.KT_OPS_LIVE_TICKET_SECRET;
  if (!value || value !== value.trim()) return null;
  return new TextEncoder().encode(value).length >= OPS_LIVE_SECRET_MIN_BYTES ? value : null;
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
 * ticket `sub` — 관리자 계정은 하나라 사용자 이름만 쓰면 API의 주체당 연결 상한(5)과 발급 상한(분당 10)이 모든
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
