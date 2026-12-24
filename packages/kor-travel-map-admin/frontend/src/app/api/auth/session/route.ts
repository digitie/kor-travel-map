import { createHash } from "node:crypto";
import type { NextRequest } from "next/server";

import { verifyAdminRequest } from "@/lib/auth";
import { SESSION_COOKIE_NAME } from "@/lib/session-cookie";

export async function GET(request: NextRequest) {
  const session = await verifyAdminRequest(request);
  const headers = new Headers({ "Cache-Control": "no-store" });
  const cookie = request.cookies.get(SESSION_COOKIE_NAME)?.value;
  if (session.status === "password_change") return new Response(null, { status: 403, headers });
  if (session.status !== "valid" || !cookie) return new Response(null, { status: 401, headers });
  // 같은 계정으로 재로그인해도 열린 확인창을 넘기지 않는다. 인증에는 쿠키만 쓴다.
  headers.set("X-Map-Session-Revision", createHash("sha256").update(cookie).digest("hex"));
  return new Response(null, { status: 204, headers });
}
