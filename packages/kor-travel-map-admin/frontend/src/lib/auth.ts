/**
 * 관리 UI 서버 인증 경계 — 공용 `@kor-travel/ui/admin-*` 위의 Map 설정 층.
 *
 * 세션 쿠키 서명·검증·폐기, Origin 판정, 신뢰 프록시 IP, 로그인 실패 제한은 공용 모듈이 맡는다
 * (common `docs/architecture/admin-server-session.md`). 이 파일에는 Map이 정하는 값만 남긴다:
 * 환경 변수 이름, audience `kor-travel-map-admin`, 쿠키 이름, 계정(`expectedSubject`), Origin 부재 허용,
 * 단일 replica용 메모리 폐기·실패 저장소, 비밀번호 해시 형식.
 *
 * 쿠키 형식(`base64url(payload).base64url(HMAC)`, payload `aud·exp·fp·iat·sid·sub·v`)은 이관 전
 * Map 구현과 같으므로 같은 비밀이면 이관 전에 발급한 쿠키도 그대로 검증된다(재로그인 불필요).
 */
import { verifyAdminPassword } from "@kor-travel/ui/admin-password";
import {
  createLoginGuard,
  createMemoryLoginRateLimitStore,
} from "@kor-travel/ui/admin-login-limit";
import {
  isSameOriginRequest,
  parseOriginList,
  parseTrustedProxyHops,
  trustedClientIp,
  type RequestHeadersLike,
} from "@kor-travel/ui/admin-request";
import {
  createAdminSession,
  createMemoryRevocationStore,
  isStrongSessionSecret,
  type AdminSession,
  type SessionRequest,
  type SessionSource,
  type SessionVerification,
} from "@kor-travel/ui/admin-session";
import { createLoginPathSanitizer } from "@kor-travel/ui/navigation";

import { SESSION_COOKIE_NAME } from "./session-cookie";

export { SESSION_COOKIE_NAME };
export const SESSION_TTL_SECONDS = 8 * 60 * 60;

const ADMIN_USERNAME_ENV = "KOR_TRAVEL_MAP_UI_ADMIN_USERNAME";
const ADMIN_PASSWORD_HASH_ENV = "KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH";
const SESSION_SECRET_ENV = "KOR_TRAVEL_MAP_UI_SESSION_SECRET";
const TRUST_PROXY_HEADERS_ENV = "KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS";
// TLS 종단 리버스 프록시(HAProxy 등)가 X-Forwarded-Proto를 주입하지 않아 요청 origin이 http로
// 재구성되는 환경에서도 same-origin 검사가 https 공개 도메인을 허용하도록, 신뢰할 브라우저 origin을
// 쉼표로 명시한다(예: https://map.digitie.mywire.org). 비우면 요청 origin 재구성에만 의존한다.
const PUBLIC_ORIGINS_ENV = "KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS";
const SESSION_AUDIENCE = "kor-travel-map-admin";
const PASSWORD_HASH_ALGORITHM = "pbkdf2_sha256";
const PASSWORD_HASH_ITERATIONS = 310_000;

type Env = Record<string, string | undefined>;

export type LoginVerification = "ok" | "invalid" | "misconfigured";

// 단일 replica 앱이라 프로세스 메모리 저장소를 고른다. `key`로 묶어 route·페이지·미들웨어 번들 층이
// 같은 표를 본다(Edge 미들웨어 isolate는 별도이며 재시작·다른 replica에는 남지 않는다 — 이관 전과 같다).
const revocations = createMemoryRevocationStore({ key: SESSION_AUDIENCE });

export function adminUsernameFromEnv(env: Env = process.env): string {
  return (env[ADMIN_USERNAME_ENV] ?? "admin").trim() || "admin";
}

function createMapAdminSession(env: Env, now?: () => number): AdminSession {
  return createAdminSession({
    audience: SESSION_AUDIENCE,
    cookieName: SESSION_COOKIE_NAME,
    secret: () => env[SESSION_SECRET_ENV],
    ttlSeconds: SESSION_TTL_SECONDS,
    expectedSubject: () => adminUsernameFromEnv(env),
    revocations,
    // 이관 전 Map은 X-Forwarded-Proto·요청 URL로 `Secure`를 정했다(운영 강제 없음). 같은 판정을 유지한다.
    https: { trustForwardedHeaders: true },
    now,
  });
}

/** 요청 처리용 세션. 비밀·계정은 요청마다 `process.env`에서 다시 읽는다. */
export const adminSession = createMapAdminSession(process.env);

export async function verifyAdminLogin(
  input: { username: string; password: string },
  env: Env = process.env,
): Promise<LoginVerification> {
  const expectedUsername = adminUsernameFromEnv(env);
  const passwordHash = env[ADMIN_PASSWORD_HASH_ENV]?.trim();
  const sessionSecret = env[SESSION_SECRET_ENV]?.trim();
  if (!passwordHash || !isStrongSessionSecret(sessionSecret)) {
    return "misconfigured";
  }
  // Map 발급 기본값은 31만 회다. 기존 Web Crypto의 unsigned long 범위로 설정 해시만 검증한다.
  const passwordMatches = await verifyAdminPassword(input.password, passwordHash, 0xffff_ffff);
  return input.username.trim() === expectedUsername && passwordMatches
    ? "ok"
    : "invalid";
}

/** 시험·운영 도구용 `pbkdf2_sha256$반복$salt$hash` 생성. 검증은 공용 `verifyAdminPassword`가 한다. */
export async function hashAdminPasswordForEnv(
  password: string,
  salt: Uint8Array = crypto.getRandomValues(new Uint8Array(16)),
  iterations = PASSWORD_HASH_ITERATIONS,
): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(password),
    "PBKDF2",
    false,
    ["deriveBits"],
  );
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", hash: "SHA-256", salt: salt as BufferSource, iterations },
    key,
    256,
  );
  return [
    PASSWORD_HASH_ALGORITHM,
    String(iterations),
    base64UrlEncode(salt),
    base64UrlEncode(new Uint8Array(bits)),
  ].join("$");
}

/** 새 세션 쿠키 값. `env`·`nowMs`는 시험이 고정할 때만 준다. */
export function createSessionCookieValue(
  source: SessionSource = null,
  env: Env = process.env,
  nowMs?: number,
): Promise<string> {
  const session =
    env === process.env && nowMs === undefined
      ? adminSession
      : createMapAdminSession(env, nowMs === undefined ? undefined : () => nowMs);
  return session.issue(adminUsernameFromEnv(env), source);
}

export async function verifySessionCookieValue(
  value: string | undefined,
  env: Env = process.env,
  nowMs?: number,
  source: SessionSource = null,
): Promise<boolean> {
  const session =
    env === process.env && nowMs === undefined
      ? adminSession
      : createMapAdminSession(env, nowMs === undefined ? undefined : () => nowMs);
  return (await session.verify(value, source)).status === "valid";
}

/** 요청의 세션 판정(`valid`·`invalid`·`misconfigured`·`unavailable`). 상태 변경 method는 폐기 표를 새로 본다. */
export function verifyAdminRequest(
  request: SessionRequest & { method?: string },
): Promise<SessionVerification> {
  return adminSession.verifyRequest(request);
}

export async function requestHasValidSession(
  request: SessionRequest & { method?: string },
): Promise<boolean> {
  return (await verifyAdminRequest(request)).status === "valid";
}

/**
 * 상태 변경 요청의 CSRF 판정. 이관 전 Map 정책을 유지한다 — Origin이 없으면 허용하고
 * (`allowMissingOrigin`), 전달 헤더(`x-forwarded-proto`·`x-forwarded-host`)로 요청 origin을 재구성하며,
 * `KOR_TRAVEL_MAP_UI_PUBLIC_ORIGINS`의 공개 origin과 같으면 허용한다. `Sec-Fetch-Site: cross-site`는
 * 공용 규칙대로 항상 거절한다.
 */
export function requestHasSameOrigin(
  request: RequestHeadersLike,
  env: Env = process.env,
): boolean {
  return isSameOriginRequest(request, {
    allowMissingOrigin: true,
    publicOrigins: parseOriginList(env[PUBLIC_ORIGINS_ENV]),
    trustForwardedHeaders: true,
  });
}

/**
 * 로그인 실패 제한 버킷. 신뢰 프록시(`KOR_TRAVEL_MAP_UI_TRUST_PROXY_HEADERS`, 참·거짓 또는 단 수)가
 * 없으면 클라이언트가 보낸 X-Forwarded-For로 우회하지 못하도록 모든 시도를 `local` 하나로 묶는다.
 * 신뢰하면 XFF의 오른쪽 N번째 값(XFF가 비면 X-Real-IP)을 쓴다.
 */
export function loginRateLimitBucket(
  request: RequestHeadersLike,
  env: Env = process.env,
): string {
  const ip = trustedClientIp(request, {
    trustedProxyHops: parseTrustedProxyHops(env[TRUST_PROXY_HEADERS_ENV]),
    realIpHeader: "x-real-ip",
  });
  return ip ? `ip:${ip}` : "local";
}

/** 신뢰 프록시 단 수(감사 기록의 클라이언트 IP에도 같은 설정을 쓴다). */
export function trustedProxyHopsFromEnv(env: Env = process.env): number {
  return parseTrustedProxyHops(env[TRUST_PROXY_HEADERS_ENV]);
}

/** 버킷당 10분 창에서 실패 5회까지(이관 전 Map 값). 같은 버킷의 동시 시도는 하나만 진행한다. */
export const loginGuard = createLoginGuard({
  stores: [
    createMemoryLoginRateLimitStore({
      key: SESSION_AUDIENCE,
      limit: 5,
      windowSeconds: 10 * 60,
    }),
  ],
});

export const sanitizeLocalPath = createLoginPathSanitizer();

function base64UrlEncode(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) {
    binary += String.fromCharCode(byte);
  }
  return btoa(binary).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}
