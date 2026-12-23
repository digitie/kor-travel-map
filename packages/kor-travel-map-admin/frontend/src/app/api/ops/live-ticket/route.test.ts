import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { TicketRateLimiter } from "@/lib/ops-live-ticket";

import { POST } from "./route";

const authState = vi.hoisted(() => ({
  actor: "ticket-test-admin",
  sameOrigin: true,
  validSession: true,
}));

vi.mock("@/lib/auth", () => ({
  requestHasSameOrigin: () => authState.sameOrigin,
  verifyAdminRequest: () =>
    Promise.resolve(
      authState.validSession
        ? { status: "valid", subject: authState.actor }
        : { status: "invalid" },
    ),
}));

const SECRET = "server-only-ops-live-ticket-secret-32bytes+";

function request(headers?: Record<string, string>) {
  return new NextRequest("http://127.0.0.1:12705/api/ops/live-ticket", {
    method: "POST",
    headers: {
      Origin: "http://127.0.0.1:12705",
      "Sec-Fetch-Site": "same-origin",
      ...headers,
    },
  });
}

function decodePayload(ticket: string): Record<string, unknown> {
  const [, payload] = ticket.split(".");
  const padded = payload.replaceAll("-", "+").replaceAll("_", "/");
  return JSON.parse(Buffer.from(padded, "base64").toString("utf8")) as Record<string, unknown>;
}

describe("ops live ticket BFF (kt1)", () => {
  afterEach(() => {
    authState.actor = "ticket-test-admin";
    authState.sameOrigin = true;
    authState.validSession = true;
    vi.unstubAllEnvs();
  });

  it("로그아웃 세션에는 발급하지 않는다", async () => {
    authState.validSession = false;
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    const response = await POST(request());
    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toContain("no-store");
  });

  it.each([
    ["Origin 없음", { Origin: "" }],
    ["Sec-Fetch-Site 없음", { "Sec-Fetch-Site": "" }],
    ["cross-site", { "Sec-Fetch-Site": "cross-site" }],
    ["same-site(같은 origin 아님)", { "Sec-Fetch-Site": "same-site" }],
  ])("%s이면 세션 검증 전에 거절한다", async (_label, headers) => {
    authState.validSession = false;
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    const response = await POST(request(headers));
    expect(response.status).toBe(403);
  });

  it("다른 origin이면 거절한다", async () => {
    authState.sameOrigin = false;
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    expect((await POST(request())).status).toBe(403);
  });

  it.each([
    ["없음", undefined],
    ["32바이트 미만", "short"],
    ["자리표시", "changeme-changeme-changeme-changeme-1"],
    ["반복 문자", "x".repeat(40)],
  ])("비밀이 %s이면 live 꺼짐 응답(200 live_disabled)이고 ticket을 내지 않는다", async (_label, value) => {
    if (value === undefined) vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", "");
    else vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", value);
    vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", SECRET);
    const response = await POST(request());
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ live_disabled: true });
  });

  it("aud·scope·origin이 결박된 30초 kt1 ticket을 발급하고 비밀을 싣지 않는다", async () => {
    authState.actor = "issue-test-admin";
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    const response = await POST(request());
    expect(response.status).toBe(200);
    const body = (await response.json()) as {
      data: { ticket: string; protocol: string; expires_at: string };
    };
    expect(body.data.protocol).toBe("kt-ops-live.v1");
    expect(body.data.ticket).toMatch(/^kt1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/);
    expect(body.data.ticket).not.toContain(SECRET);
    const payload = decodePayload(body.data.ticket);
    expect(payload).toMatchObject({
      v: 1,
      aud: "map-ops-live",
      sub: "issue-test-admin",
      scopes: ["ops:logs", "ops:metrics", "ops:read"],
      origin: "http://127.0.0.1:12705",
    });
    expect((payload.exp as number) - (payload.iat as number)).toBe(30);
  });

  it("세션 쿠키가 있으면 sub에 세션별 불투명 접미사를 붙인다(원문은 싣지 않는다)", async () => {
    authState.actor = "session-admin";
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    const response = await POST(request({ Cookie: "ktm_admin_session=secret-session-value" }));
    const body = (await response.json()) as { data: { ticket: string } };
    const sub = String(decodePayload(body.data.ticket).sub);
    expect(sub).toMatch(/^session-admin#[0-9a-f]{16}$/);
    expect(body.data.ticket).not.toContain("secret-session-value");
  });

  it("주체당 분당 10회를 넘기면 429", async () => {
    authState.actor = "rate-test-admin";
    vi.stubEnv("KT_OPS_LIVE_TICKET_SECRET", SECRET);
    for (let i = 0; i < 10; i += 1) {
      expect((await POST(request())).status).toBe(200);
    }
    const limited = await POST(request());
    expect(limited.status).toBe(429);
    expect(limited.headers.get("retry-after")).toBe("60");
  });
});

describe("TicketRateLimiter", () => {
  it("창이 지나면 다시 허용한다", () => {
    const limiter = new TicketRateLimiter(2, 1000);
    expect(limiter.allow("a", 0)).toBe(true);
    expect(limiter.allow("a", 10)).toBe(true);
    expect(limiter.allow("a", 20)).toBe(false);
    expect(limiter.allow("b", 20)).toBe(true);
    expect(limiter.allow("a", 1011)).toBe(true);
  });
});
