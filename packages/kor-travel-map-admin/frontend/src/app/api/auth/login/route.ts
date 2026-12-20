import { verifyAdminLogin } from "@/lib/password-rotation";
import { readBoundedJsonObject } from "@kor-travel/ui/admin-request";
import { NextRequest, NextResponse } from "next/server";

import { recordAuthAuditEvent } from "@/lib/auth-audit";
import {
  SESSION_COOKIE_NAME,
  adminSession,
  adminUsernameFromEnv,
  loginGuard,
  loginRateLimitBucket,
  requestHasSameOrigin,
  sanitizeLocalPath,
} from "@/lib/auth";

/** 로그인 본문 상한. 사용자명·비밀번호·이동 경로만 받으므로 4KiB면 충분하다. */
const LOGIN_BODY_MAX_BYTES = 4096;

export async function POST(request: NextRequest) {
  if (!requestHasSameOrigin(request)) {
    await recordAuthAuditEvent(request, {
      eventType: "login",
      outcome: "denied",
      reason: "invalid_origin",
    });
    return NextResponse.json({ error: "INVALID_ORIGIN" }, { status: 403 });
  }

  const body = await readBoundedJsonObject(request, LOGIN_BODY_MAX_BYTES);
  if (!body.ok) {
    await recordAuthAuditEvent(request, {
      eventType: "login",
      outcome: "denied",
      reason: body.reason === "too-large" ? "body_too_large" : "invalid_json",
    });
    return NextResponse.json({ error: "INVALID_JSON" }, { status: 400 });
  }
  const payload = body.value;
  const username = typeof payload.username === "string" ? payload.username : "";
  const password = typeof payload.password === "string" ? payload.password : "";
  const nextPath = sanitizeLocalPath(
    typeof payload.next === "string" ? payload.next : null,
  );

  // 확인 → 검증 → 실패 기록/성공 시 초기화를 한 번에 처리한다(공용 로그인 가드).
  const attempt = await loginGuard.attempt(loginRateLimitBucket(request), () =>
    verifyAdminLogin({ username, password }),
  );
  if (attempt.outcome === "limited") {
    await recordAuthAuditEvent(request, {
      attemptedUsername: username,
      eventType: "login",
      nextPath,
      outcome: "denied",
      reason: "rate_limited",
    });
    return NextResponse.json(
      { error: "RATE_LIMITED" },
      {
        status: 429,
        headers: { "Retry-After": String(attempt.retryAfterSeconds) },
      },
    );
  }
  if (attempt.outcome === "unavailable") {
    await recordAuthAuditEvent(request, {
      attemptedUsername: username,
      eventType: "login",
      nextPath,
      outcome: "failed",
      reason: "rate_limit_unavailable",
    });
    return NextResponse.json(
      { error: "AUTH_UNAVAILABLE" },
      { status: 503, headers: { "Retry-After": "5" } },
    );
  }
  if (attempt.outcome === "misconfigured") {
    await recordAuthAuditEvent(request, {
      attemptedUsername: username,
      eventType: "login",
      nextPath,
      outcome: "failed",
      reason: "misconfigured",
    });
    return NextResponse.json({ error: "AUTH_MISCONFIGURED" }, { status: 503 });
  }
  if (attempt.outcome !== "ok") {
    await recordAuthAuditEvent(request, {
      attemptedUsername: username,
      eventType: "login",
      nextPath,
      outcome: "denied",
      reason: "invalid_credentials",
    });
    return NextResponse.json({ error: "INVALID_CREDENTIALS" }, { status: 401 });
  }

  // 재로그인이면 이전 쿠키를 먼저 폐기한다. 폐기를 기록하지 못하면 복사된 옛 쿠키가 계속 유효하므로
  // 새 쿠키를 주지 않고 다시 시도하게 한다(공용 계약).
  const previous = adminSession.readCookie(request);
  if (previous && (await adminSession.revoke(previous, request)) === "unavailable") {
    return NextResponse.json(
      { error: "AUTH_UNAVAILABLE" },
      { status: 503, headers: { "Retry-After": "5" } },
    );
  }
  await recordAuthAuditEvent(request, {
    attemptedUsername: username,
    eventType: "login",
    nextPath,
    outcome: "succeeded",
    reason: "authenticated",
  });
  const response = NextResponse.json({ ok: true, next: nextPath });
  response.cookies.set(
    SESSION_COOKIE_NAME,
    await adminSession.issue(adminUsernameFromEnv(), request),
    adminSession.cookieOptions(request),
  );
  return response;
}
