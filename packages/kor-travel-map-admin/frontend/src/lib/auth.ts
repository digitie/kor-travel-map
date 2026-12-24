/**
 * 관리 UI의 세션 설정. 서명, 검증, 폐기, 출처 판정은 공용 `@kor-travel/ui/admin-*`가 맡고 여기에는 Map이 정하는
 * 값만 둔다. 로그인 흐름은 `admin-login.ts`에 있다.
 *
 * 쿠키 형식과 audience는 바꾸지 않는다. 바꾸면 모든 사용자가 다시 로그인해야 한다. 비밀번호를 바꾸거나 계정을 멈추면
 * 그 전에 받은 세션은 끝난다(`validFrom`). 계정은 비밀번호 저장소에 있으므로 이 파일은 Node에서만 쓴다. `proxy.ts`도
 * Node에서 돈다.
 */
import { createAdminAccounts } from "@kor-travel/ui/admin-accounts";
import { createAdminLoginLimit } from "@kor-travel/ui/admin-login-limit";
import {
  isSameOriginRequest,
  parseOriginList,
  type RequestHeadersLike,
  type SameOriginOptions,
} from "@kor-travel/ui/admin-request";
import {
  createAdminSession,
  createMemoryRevocationStore,
  type SessionRequest,
  type SessionVerification,
} from "@kor-travel/ui/admin-session";
import { createLoginPathSanitizer } from "@kor-travel/ui/navigation";

import { SESSION_COOKIE_NAME } from "./session-cookie";

export const SESSION_AUDIENCE = "kor-travel-map-admin";

export function adminUsername(): string {
  return process.env.KOR_TRAVEL_MAP_UI_ADMIN_USERNAME?.trim() || "admin";
}

/** 관리자 계정(ADR-140). 첫 계정의 이름과 처음 비밀번호 해시는 배포 설정에서 온다. 파일은 부를 때마다 열고 닫는다. */
export function adminAccounts() {
  return createAdminAccounts({
    path: process.env.KOR_TRAVEL_MAP_UI_PASSWORD_DB,
    username: adminUsername(),
    bootstrapHash: process.env.KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH?.trim(),
  });
}

export const adminSession = createAdminSession({
  audience: SESSION_AUDIENCE,
  cookieName: SESSION_COOKIE_NAME,
  secret: () => process.env.KOR_TRAVEL_MAP_UI_SESSION_SECRET,
  ttlSeconds: 8 * 60 * 60,
  // 웹 컨테이너가 하나라 메모리에 둔다. `key`가 같으면 route, 화면, `proxy.ts`가 같은 표를 본다.
  revocations: createMemoryRevocationStore({ key: SESSION_AUDIENCE }),
  validFrom: (username) => adminAccounts().session.validFrom(username),
  passwordChangeRequired: (username) => adminAccounts().session.passwordChangeRequired(username),
  // `Secure`는 전달 헤더와 요청 주소로 정한다. HTTP로 접속하는 개발 환경이 있어 강제하지 않는다.
  https: { trustForwardedHeaders: true },
});

/**
 * 출처 판정 설정. Origin이 없는 요청은 받는다(화면 밖 도구). 앞단이 `X-Forwarded-Proto`를 넘기지 않아도 공개 주소를
 * 알아보도록 `KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS`(쉼표로 구분)를 함께 본다.
 */
export function originOptions(): SameOriginOptions {
  return {
    allowMissingOrigin: true,
    publicOrigins: parseOriginList(process.env.KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS),
    trustForwardedHeaders: true,
  };
}

export function requestHasSameOrigin(request: RequestHeadersLike): boolean {
  return isSameOriginRequest(request, originOptions());
}

/** 요청의 세션 판정. 상태를 바꾸는 요청은 폐기 표를 새로 본다. */
export function verifyAdminRequest(
  request: SessionRequest & { method?: string },
): Promise<SessionVerification> {
  return adminSession.verifyRequest(request);
}

type Denied = Exclude<SessionVerification["status"], "valid">;

export type AdminRequest = { status: "valid"; subject: string; roles: string } | { status: Denied };

/** 로그인한 계정의 이름과 API에 넘길 역할. 역할은 요청마다 저장소에서 읽어 바꾸면 다음 요청부터 적용된다. */
export async function requestAdmin(request: SessionRequest & { method?: string }): Promise<AdminRequest> {
  const session = await verifyAdminRequest(request);
  if (session.status !== "valid") return { status: session.status };
  try {
    const account = adminAccounts().current(session.subject);
    return account
      ? { status: "valid", subject: account.username, roles: account.roles.join(",") }
      : { status: "invalid" };
  } catch {
    return { status: "unavailable" };
  }
}

/** 로그인과 계정 관리의 비밀번호 확인이 실패 횟수를 함께 센다. */
export const loginLimit = createAdminLoginLimit({ key: SESSION_AUDIENCE, perAccount: true });

export const sanitizeLocalPath = createLoginPathSanitizer();
