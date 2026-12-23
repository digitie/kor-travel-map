// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { AdminSettingsClient } from "./settings-client";

const create = vi.hoisted(() => vi.fn());
const refetch = vi.fn();
const panel = vi.hoisted(() => vi.fn<(props: {
  onIssue: (args: object) => Promise<unknown>;
  onRefresh: () => unknown;
  canEdit: boolean;
}) => null>(() => null));
vi.mock("@/components/admin-shell", () => ({ AdminShell: ({ children }: { children: React.ReactNode }) => children }));
vi.mock("@/api/adminSettings", async importOriginal => ({
  ...await importOriginal<typeof import("@/api/adminSettings")>(),
  usePublicApiKeys: () => ({ refetch }),
  issuePublicApiKey: create,
}));
vi.mock("@kor-travel/ui/settings", async importOriginal => ({
  ...await importOriginal<typeof import("@kor-travel/ui/settings")>(),
  AdminPasswordSection: () => null,
}));
vi.mock("@kor-travel/ui/public-api-keys", () => ({ ExternalKeysScreen: panel }));

afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("포커스 복귀 직전의 키 발급은 늦게 끝나도 키를 표시하거나 재조회하지 않는다", async () => {
  const client = new QueryClient();
  client.setQueryData(["admin-settings", "me"], { data: { actor: "test", roles: ["admin"] } });
  let finish!: () => void;
  create.mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ api_key: "fixture" });
  }));
  render(<QueryClientProvider client={client}><AdminSettingsClient title="설정" view="credentials" /></QueryClientProvider>);
  const [props] = panel.mock.calls.at(-1)!;
  expect(props.canEdit).toBe(true);
  const old = () => props.onIssue({});
  const pending = old();
  act(() => { window.dispatchEvent(new Event("focus")); });
  finish();
  await expect(pending).rejects.toThrow("세션");
  await expect(old()).rejects.toThrow("세션");
  expect(create).toHaveBeenCalledTimes(1);
  props.onRefresh();
  expect(refetch).not.toHaveBeenCalled();
});
