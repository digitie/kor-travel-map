// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { getJson } from "@/api/client";
import { useMapLogLive } from "@/api/live";
import { subscribeMapOps } from "@/api/map-ops";
import LogsLayout from "./layout";
import { LogsClient } from "./logs-client";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), useSearchParams: () => null }));
vi.mock("@/components/admin-shell", () => ({ AdminShell: ({ children }: { children: ReactNode }) => children }));
vi.mock("@/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  getJson: vi.fn(),
}));
vi.mock("@/api/live", () => ({ useMapLogLive: vi.fn(() => ({ state: "idle", lastEventAt: null })) }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const current = () => vi.mocked(useMapLogLive).mock.calls.at(-1)![0];

it("실시간 목록과 수신 이벤트에 같은 요청 ID를 적용하고 원장 재설정은 새 첫 쪽으로 복귀한다", async () => {
  const row = {
    at: "2026-12-14T09:00:00Z", level: "INFO", source: "system", log_id: "first",
    request_id: "trace", message: "snapshot",
  };
  let cursor = "7";
  vi.mocked(getJson).mockImplementation(async () => ({
    data: { items: [row] },
    meta: { live_cursor: cursor, ledger_id: "map-ledger", request_id: "trace", duration_ms: 1 },
  }));
  render(<LogsClient initialTab="system" />);
  await screen.findByText("snapshot");
  fireEvent.change(screen.getByLabelText("system log request ID"), { target: { value: "trace" } });
  await waitFor(() => expect(current().subs[0]?.since).toBe("7"));
  expect(vi.mocked(getJson).mock.calls.at(-1)?.[0]).toContain("request_id=trace");
  const name = current().subs[0]!.name;
  const event = (id: string) => ({
    key: id, kind: "created", ts: row.at, seq: "8", sub_ids: [name], topic: "log.tail",
    data: { ...row, request_id: id, log_id: id, message: "event " + id },
  });
  act(() => {
    current().onEvent(name, event("other"));
    current().onEvent(name, event("trace"));
  });
  await screen.findByText("event trace");
  expect(screen.queryByText("event other")).toBeNull();
  cursor = "9";
  act(() => current().onReset(name, "window_exceeded", vi.fn()));
  await waitFor(() => expect(current().subs[0]?.since).toBe("9"));
  expect(screen.queryByText("event trace")).toBeNull();
  const denied = vi.fn();
  const stop = subscribeMapOps(denied);
  try {
    act(() => current().onReset(name, "error:SCOPE_DENIED", vi.fn()));
    expect(denied).toHaveBeenCalledTimes(1);
    expect(current().enabled).toBe(false);
  } finally {
    stop();
  }
});

it("최소 상태 코드가 잘못되면 API 목록을 숨기고 필터 없는 재요청을 하지 않는다", async () => {
  vi.mocked(getJson).mockResolvedValue({ data: { items: [] }, meta: {} });
  render(<LogsClient initialTab="api" />);
  await waitFor(() => expect(getJson).toHaveBeenCalledTimes(1));
  const input = screen.getByLabelText("api log min status");
  fireEvent.change(input, { target: { value: "600" } });
  expect(screen.getByRole("alert").textContent).toContain("100부터 599");
  expect(getJson).toHaveBeenCalledTimes(1);
  fireEvent.change(input, { target: { value: "500" } });
  await waitFor(() => expect(vi.mocked(getJson).mock.calls.at(-1)?.[0]).toContain("min_status=500"));
});

it("로그 레이아웃에서 권한 거부 직후 스냅샷과 구독을 폐기하고 재확인 뒤 새 위치로 시작한다", async () => {
  let revision = "a".repeat(64);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, {
    status: 204, headers: { "X-Map-Session-Revision": revision },
  })));
  const snapshot = (id: string) => ({
    data: { items: [{ at: "2026-12-14T09:00:00Z", level: "INFO", source: "system", log_id: id, message: "기록 " + id }] },
    meta: { live_cursor: id, ledger_id: "ledger", request_id: "trace", duration_ms: 1 },
  });
  vi.mocked(getJson).mockResolvedValueOnce(snapshot("12")).mockResolvedValueOnce(snapshot("19"));
  render(<LogsLayout><LogsClient initialTab="system" /></LogsLayout>);
  await screen.findByText("기록 12");
  await waitFor(() => expect(current().enabled).toBe(true));
  act(() => current().onReset(current().subs[0].name, "error:SCOPE_DENIED", vi.fn()));
  expect(screen.queryByText("기록 12")).toBeNull();
  expect(screen.queryByLabelText("system log request ID")).toBeNull();
  revision = "b".repeat(64);
  fireEvent.click(await screen.findByRole("button", { name: "세션 다시 확인" }));
  await screen.findByText("기록 19");
  await waitFor(() => expect(current().subs[0]?.since).toBe("19"));
  expect(getJson).toHaveBeenCalledTimes(2);
});

it("잘못된 원장 위치에서는 구독하지 않고 수동 재연결로 새 스냅샷을 읽는다", async () => {
  vi.mocked(getJson)
    .mockResolvedValueOnce({ data: { items: [] }, meta: { live_cursor: "bad", ledger_id: "ledger" } })
    .mockResolvedValueOnce({ data: { items: [] }, meta: { live_cursor: "21", ledger_id: "ledger" } });
  render(<LogsClient initialTab="system" />);
  const reconnect = await screen.findByRole("button", { name: "다시 연결" });
  expect(current().enabled).toBe(false);
  expect(current().subs).toEqual([]);
  fireEvent.click(reconnect);
  await waitFor(() => expect(current().subs[0]?.since).toBe("21"));
  expect(screen.queryByRole("button", { name: "다시 연결" })).toBeNull();
});
