import { NextRequest } from "next/server";
import { afterEach, expect, it, vi } from "vitest";

import { GET as session } from "@/app/api/auth/session/route";
import { GET, POST } from "@/app/api/proxy/[...path]/route";
import { adminSession } from "@/lib/auth";
import { SESSION_COOKIE_NAME } from "@/lib/session-cookie";

import { mapOps } from "./map-ops";
import { mapActionAdapter, readMapAccess } from "./map-ops-actions";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

it("Map 세션·프록시에서 실패 서명과 동작 키를 보존하고 같은 계정의 재로그인을 구별한다", async () => {
  vi.stubEnv("KOR_TRAVEL_MAP_UI_SESSION_SECRET", crypto.randomUUID());
  vi.stubEnv("KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET", crypto.randomUUID());
  vi.stubEnv("KOR_TRAVEL_MAP_UI_ADMIN_USERNAME", "fixture-admin");
  const signal = new AbortController().signal;
  const signature = "v1:123456abcdef";
  const actionId = crypto.randomUUID();
  const target = { kind: "failure", id: signature };
  let cookie = await adminSession.issue("fixture-admin");
  // 세션 검사와 Next 프록시는 실제 경로로 실행하고 외부 전송 직전에만 응답을 대체한다.
  const upstream = vi.fn(async (url: URL, init: RequestInit) => {
    const headers = new Headers(init.headers);
    expect(headers.get("x-kor-travel-map-actor")).toBe("fixture-admin");
    expect(headers.get("x-kor-travel-map-admin-proxy-secret")).toBe(process.env.KOR_TRAVEL_MAP_ADMIN_PROXY_SECRET);
    expect(headers.has("cookie")).toBe(false);
    if (url.pathname === "/v1/ops/capabilities") {
      return Response.json({ data: { capabilities: ["failures"], actions: ["failure.ack"], topics: [] } });
    }
    if (url.pathname === "/v1/ops/failures/v1%3A123456abcdef") return Response.json({ data: { signature } });
    if (init.method === "POST") {
      expect(url.pathname).toBe("/v1/ops/actions");
      expect(headers.get("idempotency-key")).toBe(actionId);
      expect(await new Response(init.body).json()).toEqual({ action: "failure.ack", target });
    } else expect(url.pathname).toBe("/v1/ops/actions/" + actionId);
    return Response.json({ data: { action: "failure.ack", action_id: actionId, result: "accepted", target } });
  });
  vi.stubGlobal("fetch", async (path: string | URL, init: RequestInit) => {
    if (path instanceof URL) return upstream(path, init);
    const req = new NextRequest(new URL(path, "https://admin.invalid"), {
      method: init.method, headers: init.headers, body: init.body, signal: init.signal ?? undefined,
    });
    req.cookies.set(SESSION_COOKIE_NAME, cookie);
    if (path === "/api/auth/session") return session(req);
    const handler = init.method === "POST" ? POST : GET;
    const segments = req.nextUrl.pathname.slice("/api/proxy/".length).split("/").map(decodeURIComponent);
    return handler(req, { params: Promise.resolve({ path: segments }) });
  });

  const access = await readMapAccess(signal);
  if (!access) throw new Error("관리자 세션 누락");
  expect(access.revision).not.toContain(cookie);
  const { data } = await mapOps.read(signal, "/failures/" + encodeURIComponent(signature));
  expect(data).toEqual({ signature });
  const adapter = mapActionAdapter(access, signal);
  const intent = { action: "failure.ack", actionId, target: { kind: "failure_signature", id: signature } };
  expect((await adapter.run(intent)).result).toBe("accepted");
  expect((await adapter.checkStatus(actionId)).result).toBe("accepted");
  cookie = await adminSession.issue("fixture-admin");
  await expect(adapter.run(intent)).rejects.toThrow(/권한/);
  await expect(adapter.checkStatus(actionId)).rejects.toThrow(/권한/);
  expect(upstream.mock.calls.filter(([url]) => url.pathname.startsWith("/v1/ops/actions"))).toHaveLength(2);
});
