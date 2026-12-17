import { NextRequest, NextResponse } from "next/server";

import { recordAuthAuditEvent } from "@/lib/auth-audit";
import {
  SESSION_COOKIE_NAME,
  adminSession,
  adminUsernameFromEnv,
  requestHasSameOrigin,
} from "@/lib/auth";

export async function POST(request: NextRequest) {
  if (!requestHasSameOrigin(request)) {
    await recordAuthAuditEvent(request, {
      attemptedUsername: adminUsernameFromEnv(),
      eventType: "logout",
      outcome: "denied",
      reason: "invalid_origin",
    });
    return NextResponse.json({ error: "INVALID_ORIGIN" }, { status: 403 });
  }
  // `revoked`·`ignored`(이 앱이 서명하지 않은 값)면 쿠키를 지운다. `unavailable`이면 폐기가 기록되지
  // 않아 복사된 쿠키가 계속 유효하므로 쿠키를 남기고 503으로 다시 시도하게 한다(공용 계약).
  const revoked = await adminSession.revoke(adminSession.readCookie(request), request);
  if (revoked === "unavailable") {
    await recordAuthAuditEvent(request, {
      attemptedUsername: adminUsernameFromEnv(),
      eventType: "logout",
      outcome: "failed",
      reason: "revocation_unavailable",
    });
    return NextResponse.json(
      { error: "AUTH_UNAVAILABLE" },
      { status: 503, headers: { "Retry-After": "5" } },
    );
  }
  await recordAuthAuditEvent(request, {
    attemptedUsername: adminUsernameFromEnv(),
    eventType: "logout",
    outcome: "succeeded",
    reason: "user_logout",
  });
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE_NAME, "", adminSession.expiredCookieOptions(request));
  return response;
}
