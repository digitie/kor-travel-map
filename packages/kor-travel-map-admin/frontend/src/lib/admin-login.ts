/**
 * 관리 UI의 로그인, 로그아웃, 비밀번호 변경 설정. 순서와 응답은 공용 `@kor-travel/ui/admin-auth`가 정한다.
 *
 * 로그인 기록은 내부 API(`/v1/admin/auth-events`)에 보낸다. 기록하지 못해도 로그인은 진행한다.
 */
import type { AdminAuthOptions } from "@kor-travel/ui/admin-auth";
import { createAuthAuditRecorder, createHttpAuthAuditSink } from "@kor-travel/ui/admin-auth-audit";
import { trustedProxyHopsSetting } from "@kor-travel/ui/admin-request";

import { adminAccounts, adminSession, originOptions } from "./auth";
import { ADMIN_ROLES_HEADER } from "./proxy";

const recordAuthEvent = createAuthAuditRecorder({
  send: createHttpAuthAuditSink({
    url: () =>
      new URL(
        "/v1/admin/auth-events",
        process.env.KOR_TRAVEL_MAP_API_INTERNAL_URL ?? "http://127.0.0.1:12701",
      ),
    headers: () => {
      const headers: Record<string, string> = {
        "x-kor-travel-map-actor": "ui-auth",
        // 틀린 로그인도 기록해야 하므로 계정의 역할을 쓰지 않는다. 기록 API가 받는 가장 낮은 역할이다.
        [ADMIN_ROLES_HEADER]: "viewer",
      };
      const proxySecret = process.env.KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET?.trim();
      if (proxySecret) headers["x-kor-travel-map-admin-proxy-secret"] = proxySecret;
      return headers;
    },
  }),
  // 원인의 분류만 남긴다. 사용자명과 비밀은 싣지 않는다.
  onFailure: (event, cause) => {
    console.warn(`[auth-audit] ${event.eventType}/${event.outcome} 감사 기록 실패: ${cause}`);
  },
});

export const adminAuth: AdminAuthOptions = {
  session: adminSession,
  username: (attempted) => adminAccounts().login.username(attempted),
  origin: originOptions,
  // 새 이름이 비었을 때만 옛 이름(참·거짓)을 읽는다.
  trustedProxyHops: () =>
    trustedProxyHopsSetting(
      process.env.KOR_TRAVEL_MAP_UI_TRUSTED_PROXY_HOPS,
      process.env.KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS,
    ),
  record: recordAuthEvent,
};
