import { isStateChangingMethod } from "@kor-travel/ui/admin-request";
import { NextRequest, NextResponse } from "next/server";

import { requestHasSameOrigin, sanitizeLocalPath, verifyAdminRequest } from "@/lib/auth";

const PUBLIC_PATH_PREFIXES = ["/api/auth/", "/_next/", "/favicon.ico"];
const PUBLIC_EXACT_PATHS = new Set(["/login", "/api/build-info"]);

export async function middleware(request: NextRequest) {
  const pathname = request.nextUrl.pathname;
  if (isPublicPath(pathname)) {
    return NextResponse.next();
  }

  // 보호 자원의 상태 변경 요청은 CSRF 판정부터 한다(공용 미들웨어 순서). 로그인·로그아웃 route는
  // 자체 판정과 감사 기록을 하므로 공개 경로로 둔다.
  if (isStateChangingMethod(request.method) && !requestHasSameOrigin(request)) {
    return NextResponse.json({ error: "INVALID_ORIGIN" }, { status: 403 });
  }

  const session = await verifyAdminRequest(request);
  if (session.status === "valid") {
    if (pathname === "/login") {
      const redirectPath = sanitizeLocalPath(
        request.nextUrl.searchParams.get("next"),
      );
      return NextResponse.redirect(new URL(redirectPath, request.url));
    }
    return NextResponse.next();
  }
  if (session.status === "misconfigured" || session.status === "unavailable") {
    // 비밀 미설정·폐기 저장소 장애는 로그인 문제와 구분한다(fail-closed).
    return new NextResponse(null, {
      status: 503,
      headers: { "retry-after": "5", "cache-control": "no-store" },
    });
  }

  if (pathname.startsWith("/api/")) {
    return NextResponse.json({ error: "AUTH_REQUIRED" }, { status: 401 });
  }

  const nextPath = `${pathname}${request.nextUrl.search}`;
  const loginUrl = new URL("/login", request.url);
  loginUrl.searchParams.set("next", nextPath);
  return NextResponse.redirect(loginUrl);
}

function isPublicPath(pathname: string): boolean {
  return (
    PUBLIC_EXACT_PATHS.has(pathname) ||
    PUBLIC_PATH_PREFIXES.some((prefix) => pathname.startsWith(prefix))
  );
}

// 공개 정적 파일은 정해진 경로만 제외한다. `icon.svg`는 `src/app/icon.svg`(탭 아이콘)다.
// `public/maplibre/`는 prebuild가 복사하는 공개 라이브러리 worker다. `public/`에 다른 공개 파일을 더하면 여기에도 적는다.
export const config = {
  matcher: ["/((?!_next/static/|_next/image|favicon\\.ico$|icon\\.svg$|maplibre/).*)"],
};
