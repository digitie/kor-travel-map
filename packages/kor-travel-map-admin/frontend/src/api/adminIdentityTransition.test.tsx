// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render as renderBare, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { AdminShellFrame } from "@/components/admin-shell";
import { ConfirmDialogProvider } from "@/components/confirm-dialog";

// 레이아웃과 같은 순서로 확인 창 안에서 그린다.
const render = (ui: Parameters<typeof renderBare>[0]) =>
  renderBare(ui, { wrapper: ConfirmDialogProvider });

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => "/admin/settings",
}));
vi.mock("@/api/map-ops-actions", () => ({ readMapAccess: async () => null }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it.each(["null", "<html>"])("관리자 → 2xx %s → 재시도 후 조회자로 전환한다", async (invalid) => {
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0 } } });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ data: { actor: "first", roles: ["admin"] } }))
    .mockResolvedValueOnce(new Response(invalid))
    .mockResolvedValueOnce(Response.json({ data: { actor: "second", roles: ["viewer"] } }));
  vi.stubGlobal("fetch", fetcher);
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  render(
    <QueryClientProvider client={client}>
      <AdminShellFrame><p>본문</p></AdminShellFrame>
    </QueryClientProvider>,
  );
  const who = await screen.findByTestId("map-admin-identity");
  expect(who.textContent).toContain("first");
  await client.refetchQueries({ queryKey: ["admin-settings", "me"] });
  const notice = await screen.findByTestId("map-admin-roles-notice");
  expect(who.textContent).toContain("권한 확인 불가");
  expect(who.textContent).not.toContain("first");
  fireEvent.click(within(notice).getByRole("button", { name: "다시 시도" }));
  await waitFor(() => expect(who.textContent).toContain("조회자"));
  expect(who.textContent).toContain("second");
  expect(screen.queryByTestId("map-admin-roles-notice")).toBeNull();
});
