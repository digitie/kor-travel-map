// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { getJson } from "@/api/client";

import { ResourcesClient } from "./resources-client";

vi.mock("@/components/admin-shell", () => ({
  AdminShell: ({ children }: { children: ReactNode }) => children,
}));
vi.mock("@/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  getJson: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

it("세션이 거부되면 자원 경로를 호출하지 않는다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 403 })));
  render(<ResourcesClient />);
  await screen.findByRole("alert");
  expect(getJson).not.toHaveBeenCalled();
});

it("서버가 자원을 제공하지 않으면 표본을 요청하지 않는다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204, headers: { "X-Map-Session-Revision": "a".repeat(64) } })));
  vi.mocked(getJson).mockResolvedValue({ data: { capabilities: ["live"], actions: [] } });
  render(<ResourcesClient />);
  await screen.findByRole("alert");
  expect(getJson).toHaveBeenCalledTimes(1);
  expect(getJson).toHaveBeenCalledWith("/v1/ops/capabilities", { signal: expect.any(AbortSignal) });
});

it("관리자 세션에서만 자원을 읽고 권한 회수 시 다시 시도하지 않는다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 204, headers: { "X-Map-Session-Revision": "a".repeat(64) } })));
  vi.mocked(getJson)
    .mockResolvedValueOnce({ data: { capabilities: ["resources"], actions: [] } })
    .mockRejectedValueOnce({ status: 403 });
  render(<ResourcesClient />);
  expect((await screen.findByRole("alert")).textContent).toContain("세션");
  expect(getJson).toHaveBeenCalledWith("/v1/ops/resources", { signal: expect.any(AbortSignal) });
  expect(screen.queryByRole("button", { name: "다시 시도" })).toBeNull();
});

it("초점 복귀 시 자원 권한이 회수되면 진행 중인 조회를 중단한다", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, {
    status: 204, headers: { "X-Map-Session-Revision": "a".repeat(64) },
  })));
  vi.mocked(getJson)
    .mockResolvedValueOnce({ data: { capabilities: ["resources"], actions: [] } })
    .mockImplementationOnce(() => new Promise(() => {}))
    .mockResolvedValueOnce({ data: { capabilities: [], actions: [] } });
  render(<ResourcesClient />);
  await waitFor(() => expect(getJson).toHaveBeenCalledTimes(2));
  const signal = vi.mocked(getJson).mock.calls[1][1]?.signal;
  fireEvent(window, new Event("focus"));
  await screen.findByRole("alert");
  expect(signal?.aborted).toBe(true);
  expect(getJson).toHaveBeenCalledTimes(3);
});
