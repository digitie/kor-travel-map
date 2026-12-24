import { NextRequest, NextResponse } from "next/server";
import { issueOpsTicket, OPS_TICKET_TTL_SECONDS } from "@kor-travel/ui/ops-ticket";

import { requestHasSameOrigin, verifyAdminRequest } from "@/lib/auth";
import {
  MAP_ADMIN_OPS_SCOPES,
  MAP_OPS_LIVE_AUDIENCE,
  opsLiveSubject,
  opsLiveTicketSecret,
  TicketRateLimiter,
} from "@/lib/ops-live-ticket";
import { SESSION_COOKIE_NAME } from "@/lib/session-cookie";

const NO_STORE_HEADERS = {
  "Cache-Control": "no-store, max-age=0",
  Pragma: "no-cache",
} as const;
const OPS_LIVE_SUBPROTOCOL = "kt-ops-live.v1";

const limiter = new TicketRateLimiter();

export const runtime = "nodejs";

function problem(status: number, code: string) {
  return NextResponse.json({ error: code }, { status, headers: NO_STORE_HEADERS });
}

/**
 * `POST /api/ops/live-ticket` — 관리자 세션을 가진 BFF가 `WS {ops}/live`용 1회용 ticket을 발급한다(설계 §5.2).
 * 검사 순서: Origin 존재·`Sec-Fetch-Site: same-origin`·같은 origin(CSRF) → 세션 → 비밀 → 주체당 분당 10회.
 * ticket의 `origin`은 이 요청의 Origin(관리자 화면 origin)이다 — API가 WS `Origin`과 비교한다.
 */
export async function POST(request: NextRequest) {
  const started = Date.now();
  const origin = request.headers.get("origin");
  const fetchSite = request.headers.get("sec-fetch-site");
  if (!origin || fetchSite !== "same-origin" || !requestHasSameOrigin(request)) {
    return problem(403, "INVALID_ORIGIN");
  }
  const session = await verifyAdminRequest(request);
  if (session.status === "password_change") return problem(403, "PASSWORD_CHANGE_REQUIRED");
  if (session.status !== "valid") {
    return problem(401, "AUTH_REQUIRED");
  }
  const secret = opsLiveTicketSecret();
  if (secret === null) {
    // 비밀이 없거나 쓸 수 없으면 실시간 채널만 꺼진다 — 오류가 아니라 "live 꺼짐" 응답이다. 클라이언트는
    // 재시도하지 않고 REST polling 대체에 머문다(503 반복·로그인 필요 표시 없음).
    return NextResponse.json({ live_disabled: true }, { headers: NO_STORE_HEADERS });
  }
  const subject = await opsLiveSubject(session.subject, request.cookies.get(SESSION_COOKIE_NAME)?.value);
  if (!limiter.allow(subject)) {
    return NextResponse.json(
      { error: "RATE_LIMITED" },
      { status: 429, headers: { ...NO_STORE_HEADERS, "Retry-After": "60" } },
    );
  }
  const now = Math.floor(Date.now() / 1000);
  const ticket = await issueOpsTicket({
    key: secret,
    aud: MAP_OPS_LIVE_AUDIENCE,
    sub: subject,
    scopes: MAP_ADMIN_OPS_SCOPES,
    origin,
    now,
  });
  return NextResponse.json(
    {
      data: {
        ticket,
        protocol: OPS_LIVE_SUBPROTOCOL,
        expires_at: new Date((now + OPS_TICKET_TTL_SECONDS) * 1000).toISOString(),
      },
      meta: { request_id: crypto.randomUUID(), duration_ms: Date.now() - started },
    },
    { headers: NO_STORE_HEADERS },
  );
}
