/**
 * 관리 UI 로그인·로그아웃 감사 기록 — 공용 `@kor-travel/ui/admin-auth-audit` 위의 Map 설정 층.
 *
 * 기록은 예외를 던지지 않고 대기 상한(3초) 뒤에는 반환한다 — 로그인 가용성은 감사 저장에 의존하지
 * 않는다. Map이 정하는 값만 둔다: 내부 API 주소·경로(`/v1/admin/auth-events`), 행위자·proxy 비밀
 * 헤더, 신뢰 프록시 설정, 실패 경고 문구(사용자명·헤더·비밀은 싣지 않는다).
 */
import {
  auditContextFromRequest,
  createAuthAuditRecorder,
  createHttpAuthAuditSink,
  type AuthAuditEvent,
} from "@kor-travel/ui/admin-auth-audit";
import type { HeaderReader } from "@kor-travel/ui/admin-request";

import { trustedProxyHopsFromEnv } from "./auth";

import { ADMIN_ROLES_HEADER, sessionRolesHeader } from "@/lib/admin-roles";

const ADMIN_PROXY_SECRET_ENV = "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET";
const AUTH_AUDIT_ACTOR = "ui-auth";
/**
 * 감사 기록 요청의 상한. 로그인/로그아웃은 감사 저장에 의존하지 않는다 —
 * API가 멈춰 있어도 로그인 응답이 이 시간 이상 붙잡히지 않는다.
 */
const AUTH_AUDIT_TIMEOUT_MS = 3_000;

type MapAuthAuditEvent = Pick<
  AuthAuditEvent,
  "attemptedUsername" | "eventType" | "nextPath" | "outcome" | "reason"
>;

function internalBase(): string {
  return process.env.KOR_TRAVEL_MAP_API_INTERNAL_URL ?? "http://127.0.0.1:12701";
}

const record = createAuthAuditRecorder({
  send: createHttpAuthAuditSink({
    url: () => new URL("/v1/admin/auth-events", internalBase()),
    headers: () => {
      const headers: Record<string, string> = {
        "x-kor-travel-map-actor": AUTH_AUDIT_ACTOR,
        // production API는 역할 헤더가 없는 BFF 요청을 거부한다(fail-closed). 기록 쓰기는 조회자 등급이다.
        [ADMIN_ROLES_HEADER]: sessionRolesHeader(),
      };
      const proxySecret = process.env[ADMIN_PROXY_SECRET_ENV]?.trim();
      if (proxySecret) {
        headers["x-kor-travel-map-admin-proxy-secret"] = proxySecret;
      }
      return headers;
    },
  }),
  timeoutMs: AUTH_AUDIT_TIMEOUT_MS,
  // 감사 기록 누락을 남긴다. 사용자명·header·proxy secret은 싣지 않는다(원인 분류만).
  onFailure: (event, cause) => {
    console.warn(`[auth-audit] ${event.eventType}/${event.outcome} 감사 기록 실패: ${cause}`);
  },
});

/**
 * 감사 행 하나를 보낸다. 클라이언트 IP는 신뢰 프록시 설정이 있을 때만 채운다. 브라우저가 보낸
 * `x-request-id`는 상관 키를 위조할 수 있으므로 감사 행에 싣지 않는다(공용 기본값).
 */
export async function recordAuthAuditEvent(
  request: { headers: HeaderReader },
  event: MapAuthAuditEvent,
): Promise<void> {
  await record({
    ...event,
    ...auditContextFromRequest(request, {
      trustedProxyHops: trustedProxyHopsFromEnv(),
      realIpHeader: "x-real-ip",
    }),
  });
}
