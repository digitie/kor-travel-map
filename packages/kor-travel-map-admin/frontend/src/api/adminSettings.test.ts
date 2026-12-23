import { describe, expect, it, vi } from "vitest";

import { changePublicApiKey, issuePublicApiKey, readAdminIdentity, readPublicApiKeyUsage, toAuthEventRow } from "./adminSettings";

describe("설정 화면 어댑터", () => {
  it("감사 이벤트를 공용 AuthEventRow로 바꾸고 denied·failed는 실패로 본다", () => {
    const base = {
      auth_event_id: "ae_1",
      event_type: "login" as const,
      created_at: "2026-12-17T01:02:03+00:00",
      attempted_username: "admin",
      reason: "bad password",
      client_ip: "10.0.0.1",
      user_agent: " Firefox ",
    };
    expect(toAuthEventRow({ ...base, outcome: "denied" })).toEqual({
      id: "ae_1",
      at: "2026-12-17T01:02:03+00:00",
      type: "login",
      outcome: "failure",
      username: "admin",
      reason: "bad password",
      client: "10.0.0.1 · Firefox",
    });
    expect(toAuthEventRow({ ...base, outcome: "failed" }).outcome).toBe("failure");
    const success = toAuthEventRow({
      ...base, outcome: "succeeded", client_ip: null, user_agent: null,
    });
    expect(success.outcome).toBe("success");
    expect(success.client).toBeNull();
  });
});

it("키 발급·바꾸기·사용량은 봉투를 벗기고 바뀐 항목만 보낸다", async () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const answer = (data: unknown) => fetcher.mockResolvedValueOnce(Response.json({ data, meta: {} }));
  try {
    answer({ api_key: "fixture", item: { id: "k1" } });
    const input = { label: "시험", scopes: ["public:read"], sites: [], expires_at: null, per_minute: 60, per_day: null };
    await expect(issuePublicApiKey(input)).resolves.toEqual({ api_key: "fixture", item: { id: "k1" } });
    expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual(input);
    answer({ id: "k1" });
    await changePublicApiKey("k1", { per_day: null });
    const [url, init] = fetcher.mock.calls[1];
    expect(url).toContain("/v1/admin/public-api-keys/k1");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body)).toEqual({ per_day: null });
    expect(init.headers["Idempotency-Key"]).toBeTruthy();
    answer({ items: [{ day: "2026-12-23", operation: "/v1/features", requests: 3, limited: 0 }] });
    await expect(readPublicApiKeyUsage("k1", new AbortController().signal)).resolves.toHaveLength(1);
  } finally {
    vi.unstubAllGlobals();
  }
});

it("identity는 최상위 null과 비JSON 성공을 HTTP·전송 실패와 구분한다", async () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const read = () => readAdminIdentity(new AbortController().signal);
  try {
    for (const body of ["null", "<html>", ""]) {
      fetcher.mockResolvedValueOnce(new Response(body));
      await expect(read()).resolves.toBeNull();
    }
    fetcher.mockResolvedValueOnce(new Response("denied", { status: 403 }));
    await expect(read()).rejects.toMatchObject({ status: 403 });
    fetcher.mockRejectedValueOnce(new TypeError("disconnected"));
    await expect(read()).rejects.toThrow("disconnected");
  } finally {
    vi.unstubAllGlobals();
  }
});
