import { NextRequest } from "next/server";
import { expect, it, vi } from "vitest";

import { verifyAdminRequest } from "@/lib/auth";
import { SESSION_COOKIE_NAME } from "@/lib/session-cookie";

import { GET } from "./route";

vi.mock("@/lib/auth", () => ({ verifyAdminRequest: vi.fn() }));

it.each([true, false])("세션 확인 결과만 반환하고 캐시를 막는다 (%s)", async (valid) => {
  vi.mocked(verifyAdminRequest).mockResolvedValueOnce(
    valid
      ? { status: "valid", subject: "admin", sid: "s", issuedAt: 0, expiresAt: 1 }
      : { status: "invalid" },
  );
  const req = new NextRequest("https://example.test/api/auth/session");
  req.cookies.set(SESSION_COOKIE_NAME, "test-session");
  const response = await GET(req);
  const revision = response.headers.get("X-Map-Session-Revision");
  if (valid) expect(revision).toMatch(/^[a-f0-9]{64}$/);
  else expect(revision).toBeNull();
  expect(verifyAdminRequest).toHaveBeenCalledWith(req);
  expect(response.status).toBe(valid ? 204 : 401);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(await response.text()).toBe("");
});
