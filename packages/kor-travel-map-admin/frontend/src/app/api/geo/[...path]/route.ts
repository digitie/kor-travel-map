import { NextRequest } from "next/server";

import { requestHasSameOrigin, verifyAdminRequest } from "@/lib/auth";

const GEO_BASE =
  process.env.KOR_TRAVEL_GEO_INTERNAL_URL ??
  process.env.NEXT_PUBLIC_KOR_TRAVEL_GEO_BASE_URL ??
  "http://127.0.0.1:12501";
type GeoProxyRequestInit = RequestInit & { duplex?: "half" };
const GEO_API_KEY_ENV = "KOR_TRAVEL_GEO_API_KEY";
const GEO_API_KEY_HEADER = "X-KTG-API-Key";
const GEO_API_KEY_PATTERN = /^[A-Za-z0-9]{32}$/;
/** 화면(`src/api/korTravelGeo.ts`)이 쓰는 조회만 중계한다. 새 조회가 필요하면 여기에 더한다. */
const GEO_PATHS = new Set(["v2/geocode", "v2/reverse", "v2/search"]);

async function proxy(
  request: NextRequest,
  context: { params: Promise<{ path: string[] }> },
) {
  // proxy.ts와 별도로 route에서도 세션을 확인한 뒤에만 서버 자격으로 호출한다.
  const session = await verifyAdminRequest(request);
  if (session.status === "invalid") {
    return Response.json(
      { error: "AUTH_REQUIRED" },
      { status: 401, headers: { "cache-control": "no-store" } },
    );
  }
  if (session.status === "password_change") {
    return Response.json(
      { error: "PASSWORD_CHANGE_REQUIRED" },
      { status: 403, headers: { "cache-control": "no-store" } },
    );
  }
  if (session.status !== "valid") {
    return new Response(null, {
      status: 503,
      headers: { "retry-after": "5", "cache-control": "no-store" },
    });
  }
  const path = (await context.params).path.join("/");
  if (!GEO_PATHS.has(path) || !requestHasSameOrigin(request)) {
    return new Response("Forbidden", { status: 403 });
  }
  const apiKey = process.env[GEO_API_KEY_ENV] ?? "";
  if (!GEO_API_KEY_PATTERN.test(apiKey)) {
    return Response.json(
      {
        detail: "kor-travel-geo 공개 API 키 설정이 유효하지 않습니다.",
        code: "GEO_API_KEY_NOT_CONFIGURED",
      },
      { status: 503 },
    );
  }
  const target = buildGeoTarget(path, request.nextUrl.search);
  const init: GeoProxyRequestInit = {
    method: request.method,
    headers: forwardedHeaders(request.headers, apiKey),
    cache: "no-store",
    signal: request.signal,
  };
  if (request.body !== null) {
    init.body = request.body;
    init.duplex = "half";
  }
  const response = await fetch(target, init);
  if (await isGeoCredentialRejection(response)) {
    return Response.json(
      {
        detail: "kor-travel-geo가 Map UI 공개 API 키를 거부했습니다.",
        code: "GEO_API_KEY_REJECTED",
      },
      { status: 503 },
    );
  }
  return new Response(response.body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") ?? "application/json",
    },
  });
}

function buildGeoTarget(path: string, search: string): URL {
  const base = GEO_BASE.endsWith("/") ? GEO_BASE : `${GEO_BASE}/`;
  const target = new URL(path, base);
  const params = new URLSearchParams(search);
  for (const [key, value] of params) {
    if (key === "key") continue;
    target.searchParams.append(key, value);
  }
  return target;
}

function forwardedHeaders(headers: Headers, apiKey: string): Headers {
  const result = new Headers();
  const accept = headers.get("accept");
  const contentType = headers.get("content-type");
  if (accept) result.set("accept", accept);
  if (contentType) result.set("content-type", contentType);
  result.set(GEO_API_KEY_HEADER, apiKey);
  return result;
}

async function isGeoCredentialRejection(response: Response): Promise<boolean> {
  if (response.status === 401) return true;
  if (response.status !== 400) return false;

  let payload: unknown;
  try {
    payload = await response.clone().json();
  } catch {
    return false;
  }
  if (!isRecord(payload) || !isRecord(payload.error)) return false;
  return payload.error.code === "E0100" && payload.error.field === "key";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export const POST = proxy;
