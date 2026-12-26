// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { ApiTestClient } from "./api-test-client";

vi.mock("@/components/admin-shell", () => ({
  AdminShell: ({ children }: { children: ReactNode }) => <main>{children}</main>,
}));
vi.mock("@/api/adminSettings", async () => {
  const { parseAdminRoles } = await import("@kor-travel/ui/admin-identity");
  return {
    useMapAdminRoles: () => ({
      identity: { isSuccess: true, isPending: false, data: { data: { actor: "qa" } } },
      roles: parseAdminRoles(["admin"]),
    }),
  };
});

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("점검 요청이 오류로 끝나면 까닭과 요청 번호를 보인다", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(
    JSON.stringify({ type: "about:blank", status: 503, detail: "점검 요청을 처리하지 못했습니다.", request_id: "r-503" }),
    { status: 503, headers: { "Content-Type": "application/problem+json" } },
  )));
  render(<ApiTestClient />);
  fireEvent.click(screen.getByRole("button", { name: "지도 데이터베이스 점검" }));
  expect(await screen.findByText(/점검 요청을 처리하지 못했습니다\./)).toBeTruthy();
  expect(document.body.textContent).toContain("r-503");
});
