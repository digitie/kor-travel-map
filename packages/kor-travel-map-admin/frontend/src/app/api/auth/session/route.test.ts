import { NextRequest } from "next/server";
import { expect, it, vi } from "vitest";

import { requestHasValidSession } from "@/lib/auth";

import { GET } from "./route";

vi.mock("@/lib/auth", () => ({ requestHasValidSession: vi.fn() }));

it.each([true, false])("세션 확인 결과만 반환하고 캐시를 막는다 (%s)", async (valid) => {
  vi.mocked(requestHasValidSession).mockResolvedValueOnce(valid);
  const req = new NextRequest("https://example.test/api/auth/session");
  const response = await GET(req);
  expect(requestHasValidSession).toHaveBeenCalledWith(req);
  expect(response.status).toBe(valid ? 204 : 401);
  expect(response.headers.get("cache-control")).toBe("no-store");
  expect(await response.text()).toBe("");
});
