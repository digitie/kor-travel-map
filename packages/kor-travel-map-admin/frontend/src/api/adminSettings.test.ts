import { describe, expect, it } from "vitest";

import { toAuthEventRow, toPublicApiKeyRow } from "./adminSettings";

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

  it("공개 API 키를 공용 PublicApiKeyRow로 바꾼다", () => {
    expect(
      toPublicApiKeyRow({
        public_api_key_id: "pak_1",
        key_hint: "abcdef",
        state: "revoked",
        created_at: "2026-12-17T00:00:00+00:00",
        revoked_at: "2026-12-17T01:00:00+00:00",
      }),
    ).toEqual({
      id: "pak_1",
      label: null,
      keyHint: "abcdef",
      state: "revoked",
      createdAt: "2026-12-17T00:00:00+00:00",
      revokedAt: "2026-12-17T01:00:00+00:00",
    });
  });
});
