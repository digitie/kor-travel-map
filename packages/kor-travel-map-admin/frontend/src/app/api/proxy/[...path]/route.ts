import { BffTargetError, createBffHandler } from "@kor-travel/ui/admin-bff";
import { NextRequest } from "next/server";

import { requestAdmin } from "@/lib/auth";
import { ManualFeatureCreateCredentialError } from "@/lib/manual-feature-create";
import {
  buildMapProxyTarget,
  manualFeatureCreateHeaders,
  MAP_PROXY_PUBLIC_PATH_PREFIX,
  MAP_PROXY_TARGETS,
  mapProxyInternalBase,
  mapProxyPrincipalHeaders,
} from "@/lib/proxy";

function problemJson(
  status: number,
  code: string,
  detail: string,
  title = detail,
  headers?: Record<string, string>,
): Response {
  const requestId = crypto.randomUUID();
  return Response.json(
    {
      type: `https://kor-travel-map/errors/${code.toLowerCase().replaceAll("_", "-")}`,
      title,
      status,
      detail,
      code,
      errors: [],
      request_id: requestId,
    },
    {
      status,
      headers: {
        "Content-Type": "application/problem+json",
        "Cache-Control": "no-store",
        "X-Request-ID": requestId,
        ...headers,
      },
    },
  );
}

// route가 먼저 검증한 내부 경로를 인가 단계(수동 생성 token 판정)에 넘긴다.
const targetPaths = new WeakMap<Request, string>();

/**
 * 공용 BFF handler. 요청·응답 헤더 허용 목록, 요청 ID 재발급, 취소(499)·연결 실패(502)는 공용 계약이다.
 * 내부 API의 3xx(FastAPI 끝 슬래시 307 등)는 내부 경로를 `/api/proxy` 접두로 바꾼 것만 전달하고,
 * 다른 origin을 가리키면 502로 닫는다. 생성 응답(201)의 `Location`도 같은 규칙으로 바꾼다.
 */
const proxy = createBffHandler({
  ...MAP_PROXY_TARGETS,
  internalBase: () => mapProxyInternalBase(),
  publicPathPrefix: MAP_PROXY_PUBLIC_PATH_PREFIX,
  allowRedirects: true,
  authorize: async (request) => {
    const admin = await requestAdmin(request);
    if (admin.status === "invalid") {
      return Response.json({ error: "AUTH_REQUIRED" }, { status: 401 });
    }
    if (admin.status === "password_change") {
      return problemJson(403, "PASSWORD_CHANGE_REQUIRED", "임시 비밀번호를 먼저 바꿔야 합니다.");
    }
    if (admin.status !== "valid") {
      return problemJson(
        503,
        "ADMIN_SESSION_UNAVAILABLE",
        "Admin session could not be verified.",
        "Admin session unavailable",
        { "Retry-After": "5" },
      );
    }
    let manualHeaders: Record<string, string>;
    try {
      manualHeaders = manualFeatureCreateHeaders(
        request.method,
        targetPaths.get(request) ?? "",
      );
    } catch (error) {
      if (error instanceof ManualFeatureCreateCredentialError) {
        return problemJson(
          503,
          "MANUAL_FEATURE_CREATE_BFF_NOT_READY",
          "Manual feature create BFF credential is not configured.",
          "Manual feature create BFF not ready",
        );
      }
      throw error;
    }
    return {
      headers: { ...mapProxyPrincipalHeaders(admin.subject, admin.roles), ...manualHeaders },
    };
  },
});

/**
 * 공용 handler도 같은 검증을 하지만, Map 오류 본문(problem+json·request_id)과 다시 인코딩할 수 없는
 * segment(URIError)의 400 정규화를 위해 먼저 확인한다. credential 조립·fetch 전에 닫힌다.
 */
function checkTarget(path: string[], request: NextRequest): string | Response {
  // 공개 주소의 키를 관리자 자격으로 내부에 전달하거나 리디렉션에 싣지 않는다.
  if (
    request.nextUrl.searchParams.has("key") ||
    request.headers.has("X-KTM-API-Key") ||
    request.headers.has("X-Kor-Travel-Map-Api-Key")
  ) {
    return problemJson(400, "BAD_REQUEST", "외부 키는 공개 읽기 API에만 보낼 수 있습니다.");
  }
  try {
    return buildMapProxyTarget(path, request.nextUrl.search, mapProxyInternalBase()).pathname;
  } catch (error) {
    if (error instanceof BffTargetError) {
      return problemJson(error.status, error.code, error.message);
    }
    throw error;
  }
}

/** 읽기(GET): 검증만 하고 상태를 남기지 않는다 — 수동 생성 credential은 POST에만 붙는다. */
export async function GET(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  const checked = checkTarget(path, request);
  return checked instanceof Response ? checked : proxy(request, path);
}

/** 쓰기: 검증한 내부 경로를 인가 단계(수동 생성 token 판정)에 넘긴다. */
async function handleWrite(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;
  const checked = checkTarget(path, request);
  if (checked instanceof Response) return checked;
  // 로그인 기록은 로그인·로그아웃 route가 서버에서만 남긴다. 브라우저는 읽기만 한다.
  if (checked === "/v1/admin/auth-events") {
    return problemJson(403, "FORBIDDEN", "로그인 기록은 화면에서 남길 수 없습니다.");
  }
  targetPaths.set(request, checked);
  return proxy(request, path);
}

export const POST = handleWrite;
export const PUT = handleWrite;
export const PATCH = handleWrite;
export const DELETE = handleWrite;
