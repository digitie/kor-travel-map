import { createAdminPageGate } from "@kor-travel/ui/admin-auth";
import { type NextRequest, NextResponse } from "next/server";

import { adminSession, originOptions, sanitizeLocalPath } from "@/lib/auth";

// `/login`은 공용 검사가 다룬다. 로그인과 로그아웃 route는 스스로 출처를 판정하고 기록을 남긴다.
const PUBLIC_PATH_PREFIXES = ["/api/auth/", "/_next/", "/favicon.ico"];
const PUBLIC_EXACT_PATHS = new Set(["/api/build-info"]);

const gate = createAdminPageGate({
  session: adminSession,
  origin: originOptions,
  sanitizeNext: sanitizeLocalPath,
});

export async function proxy(request: NextRequest) {
  const { pathname } = request.nextUrl;
  if (
    PUBLIC_EXACT_PATHS.has(pathname) ||
    PUBLIC_PATH_PREFIXES.some((prefix) => pathname.startsWith(prefix))
  ) {
    return NextResponse.next();
  }
  return (await gate(request)) ?? NextResponse.next();
}

// 공개 정적 파일은 정해진 경로만 제외한다. `icon.svg`는 `src/app/icon.svg`(탭 아이콘)다.
// `public/maplibre/`는 prebuild가 복사하는 공개 라이브러리 worker다. `public/`에 다른 공개 파일을 더하면 여기에도 적는다.
export const config = {
  matcher: ["/((?!_next/static/|_next/image|favicon\\.ico$|icon\\.svg$|maplibre/).*)"],
};
