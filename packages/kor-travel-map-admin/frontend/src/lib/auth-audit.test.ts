// @vitest-environment node

import type { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import { recordAuthAuditEvent } from "./auth-audit";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("admin 인증 감사", () => {
  it("각 기록 요청을 UUID idempotency key와 함께 전송한다", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("fetch", fetchMock);
    vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", "a".repeat(32));
    const request = {
      headers: new Headers({ "x-request-id": "e2e-auth-audit" }),
    } as unknown as NextRequest;

    await recordAuthAuditEvent(request, {
      attemptedUsername: "admin",
      eventType: "login",
      outcome: "succeeded",
      reason: "authenticated",
    });

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [target, options] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(new URL(target).pathname).toBe("/v1/admin/auth-events");
    expect(new Headers(options.headers).get("idempotency-key")).toMatch(
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/,
    );
    // 브라우저가 보낸 요청 ID는 감사 상관 키를 위조할 수 있어 싣지 않는다(공용 admin-auth-audit 기본값).
    expect(JSON.parse(String(options.body))).toMatchObject({
      request_id: null,
    });
    expect(new Headers(options.headers).get("x-kor-travel-map-actor")).toBe("ui-auth");
    expect(new Headers(options.headers).get("x-kor-travel-map-admin-proxy-secret")).toBe(
      "a".repeat(32),
    );
  });

  it("감사 API가 응답하지 않아도 짧은 timeout 뒤 로그인 흐름으로 돌아온다", async () => {
    // 로그인은 감사 기록 저장에 의존하지 않는다 — 걸린 fetch가 로그인 응답을 붙잡으면 안 된다.
    vi.useFakeTimers();
    try {
      const fetchMock = vi.fn(
        (_target: unknown, options: RequestInit) =>
          new Promise((_resolve, reject) => {
            options.signal?.addEventListener("abort", () =>
              reject(new DOMException("timed out", "AbortError")),
            );
          }),
      );
      vi.stubGlobal("fetch", fetchMock);
      vi.spyOn(console, "warn").mockImplementation(() => undefined);
      const request = { headers: new Headers() } as unknown as NextRequest;

      let settled = false;
      const pending = recordAuthAuditEvent(request, {
        eventType: "login",
        outcome: "failed",
        reason: "invalid_credentials",
      }).then(() => {
        settled = true;
      });
      await vi.advanceTimersByTimeAsync(2_999);
      expect(settled).toBe(false);
      await vi.advanceTimersByTimeAsync(1);
      await pending;
      expect(settled).toBe(true);
      const [, options] = fetchMock.mock.calls[0] as [unknown, RequestInit];
      expect(options.signal?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  });

  it("감사 기록이 실패하거나 시간을 넘기면 비밀값 없이 경고를 남긴다", async () => {
    const secret = "s".repeat(32);
    vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", secret);
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const request = { headers: new Headers() } as unknown as NextRequest;
    const event = { eventType: "login", outcome: "failed", reason: "x" } as const;

    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new DOMException("timed out", "TimeoutError")),
    );
    await recordAuthAuditEvent(request, event);
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 503 }));
    await recordAuthAuditEvent(request, event);

    expect(warn).toHaveBeenCalledTimes(2);
    const logged = JSON.stringify(warn.mock.calls);
    expect(logged).toContain("TimeoutError");
    expect(logged).toContain("503");
    expect(logged).not.toContain(secret);
  });
});
