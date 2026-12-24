/**
 * Map 관리 BFF(`/api/proxy/[...path]` → 내부 API) 설정 층.
 *
 * 대상 검증·헤더 허용 목록·취소·시간 초과·304·Location 처리는 공용 `@kor-travel/ui/admin-bff`가 맡는다.
 * 여기에는 Map 고유 정책만 둔다: 허용 경로(`/v1/` + `/health`·`/version`), 행위자·proxy 비밀 헤더,
 * 수동 Feature 생성 token 헤더(서버 전용 값, 브라우저 값은 허용 목록에서 이미 버려진다).
 */
import {
  BffTargetError,
  buildBffTarget,
  type BffTargetOptions,
} from "@kor-travel/ui/admin-bff";

import {
  ADMIN_FEATURE_CREATE_PATH,
  ADMIN_FEATURE_CREATE_TOKEN_HEADER,
  manualFeatureCreateToken,
} from "@/lib/manual-feature-create";

/** API가 proxy 비밀과 함께만 믿는 역할 헤더. */
export const ADMIN_ROLES_HEADER = "X-Kor-Travel-Map-Roles";
const ADMIN_PROXY_SECRET_ENV = "KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET";
const ADMIN_FEATURE_REQUEST_RESOLUTION_PATH =
  /^\/v1\/admin\/feature-requests\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/(?:approve|reject)$/i;
// CSV import는 manual_feature_* 열이 실릴 때만 API가 생성 token을 요구한다(F2).
// BFF는 multipart 본문을 열지 않으므로 두 import 경로에는 token이 **구성돼 있으면**
// 항상 부착한다 — 미구성 스택에서 manual 없는 CSV가 죽지 않게 optional이다.
const ADMIN_CURATION_IMPORT_PATHS =
  /^\/v1\/admin\/curations\/(?:imports\/preview|import-plans\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/commit)$/i;

/** 브라우저가 이 BFF에 닿는 경로 접두. 생성 응답 `Location`을 이 접두로 바꿔 전달한다. */
export const MAP_PROXY_PUBLIC_PATH_PREFIX = "/api/proxy";

/** 내부 API 중 BFF로 열어 두는 경로. */
export const MAP_PROXY_TARGETS: BffTargetOptions = {
  allowPrefixes: ["/v1/"],
  allowExact: ["/health", "/version"],
};

export function mapProxyInternalBase(
  env: Record<string, string | undefined> = process.env,
): string {
  return env.KOR_TRAVEL_MAP_API_INTERNAL_URL ?? "http://127.0.0.1:12701";
}

/**
 * catch-all segment로 내부 대상 URL을 만든다. 공용 `buildBffTarget`에 Map 허용 경로를 준다.
 * 짝 없는 서러게이트처럼 다시 인코딩할 수 없는 segment는 공용 함수가 `URIError`를 던지므로
 * 같은 400 거절로 정규화한다.
 */
export function buildMapProxyTarget(
  segments: readonly string[],
  search: string,
  internalBase: string,
): URL {
  try {
    return buildBffTarget(segments, search, internalBase, MAP_PROXY_TARGETS);
  } catch (error) {
    if (error instanceof URIError) {
      throw new BffTargetError(
        400,
        "ADMIN_PROXY_TARGET_REJECTED",
        "프록시 대상 경로가 올바르지 않습니다.",
      );
    }
    throw error;
  }
}

/** 내부 API가 BFF principal로 인정하는 행위자·proxy 비밀 헤더. 비밀이 비면 보내지 않는다. */
export function mapProxyPrincipalHeaders(
  actor: string,
  roles: string,
  env: Record<string, string | undefined> = process.env,
): Record<string, string | undefined> {
  return {
    "X-Kor-Travel-Map-Actor": actor,
    // 계정의 역할. API가 조회 viewer, 운영 operator, 삭제·설정·키 admin으로 가른다. 브라우저가 보낸
    // 같은 헤더는 공용 BFF 헤더 허용 목록에서 이미 버려진다.
    [ADMIN_ROLES_HEADER]: roles,
    "X-Kor-Travel-Map-Admin-Proxy-Secret": env[ADMIN_PROXY_SECRET_ENV]?.trim() || undefined,
  };
}

/**
 * 수동 Feature 생성·요청 결정 POST에 붙일 서버 전용 생성 token 헤더. 필수 경로에서 token이
 * 설정되지 않았으면 `ManualFeatureCreateCredentialError`를 던진다(호출자가 503으로 닫는다).
 */
export function manualFeatureCreateHeaders(
  method: string,
  pathname: string,
  env: Record<string, string | undefined> = process.env,
): Record<string, string> {
  const requiresManualFeatureCreateCredential =
    pathname === ADMIN_FEATURE_CREATE_PATH ||
    ADMIN_FEATURE_REQUEST_RESOLUTION_PATH.test(pathname);
  const isCurationImport = ADMIN_CURATION_IMPORT_PATHS.test(pathname);
  if (
    method.toUpperCase() !== "POST" ||
    (!requiresManualFeatureCreateCredential && !isCurationImport)
  ) {
    return {};
  }
  if (isCurationImport && !requiresManualFeatureCreateCredential) {
    try {
      return { [ADMIN_FEATURE_CREATE_TOKEN_HEADER]: manualFeatureCreateToken(env) };
    } catch {
      // token 미구성 스택: manual 행 없는 CSV는 그대로 동작해야 한다. manual 행이
      // 실리면 API 가드가 403으로 fail-close한다.
      return {};
    }
  }
  return { [ADMIN_FEATURE_CREATE_TOKEN_HEADER]: manualFeatureCreateToken(env) };
}
