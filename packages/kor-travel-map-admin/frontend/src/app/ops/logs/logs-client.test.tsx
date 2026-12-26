// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import Link from "next/link";
import type { ReactNode } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { getJson } from "@/api/client";
import { useMapLogLive } from "@/api/live";
import { invalidateMapOps, subscribeMapOps } from "@/api/map-ops";
import { readMapAccess } from "@/api/map-ops-actions";
import { MapMenuSession, useMenuCapabilities } from "@/components/map-menu-session";
import CallDetailPage from "./calls/[callId]/page";
import LogRequestPage from "./request/[requestId]/page";
import LogsLayout from "./layout";
import { LogsClient } from "./logs-client";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }), useSearchParams: () => null, useParams: () => ({ requestId: "trace", callId: "c_" + "1".repeat(32) }) }));
vi.mock("@/components/admin-shell", () => ({ AdminShell: ({ children }: { children: ReactNode }) => children }));
vi.mock("@/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  getJson: vi.fn(),
}));
vi.mock("@/api/live", () => ({ useMapLogLive: vi.fn(() => ({ state: "idle", lastEventAt: null })) }));

vi.mock("@/api/map-ops-actions", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/map-ops-actions")>()),
  readMapAccess: vi.fn(),
}));

function rights(capabilities = ["logs", "calls", "live"], topics = ["log.tail"]) {
  return {
    capabilities: new Set(capabilities), topics: new Set(topics),
    actions: new Set<string>(), revision: JSON.stringify([capabilities, topics]),
  };
}

beforeEach(() => {
  vi.mocked(readMapAccess).mockReset().mockResolvedValue(rights());
});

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
  render(<LogsLayout><LogsClient initialTab="system" /></LogsLayout>);
  await screen.findByText("snapshot");
  fireEvent.change(screen.getByRole("textbox", { name: "실시간 로그 요청 번호" }), { target: { value: "trace" } });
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
    expect(screen.queryByRole("textbox", { name: "실시간 로그 요청 번호" })).toBeNull();
  } finally {
    stop();
  }
});

it("최소 상태 코드가 잘못되면 API 목록을 숨기고 필터 없는 재요청을 하지 않는다", async () => {
  vi.mocked(getJson).mockResolvedValue({ data: { items: [] }, meta: {} });
  render(<LogsLayout><LogsClient initialTab="api" /></LogsLayout>);
  await waitFor(() => expect(getJson).toHaveBeenCalledTimes(1));
  const input = screen.getByRole("textbox", { name: "최소 상태 코드" });
  fireEvent.change(input, { target: { value: "600" } });
  expect(screen.getByRole("alert").textContent).toContain("100부터 599");
  expect(getJson).toHaveBeenCalledTimes(1);
  fireEvent.change(input, { target: { value: "500" } });
  await waitFor(() => expect(vi.mocked(getJson).mock.calls.at(-1)?.[0]).toContain("min_status=500"));
});

it("실시간 탭을 다녀와도 호출 필터를 유지하고 요청 ID를 호출 조건에 섞지 않는다", async () => {
  vi.mocked(getJson).mockResolvedValue({
    data: { items: [] }, meta: { live_cursor: "7", ledger_id: "ledger" },
  });
  const view = (tab: string) => <LogsLayout><LogsClient initialTab={tab} /></LogsLayout>;
  const { rerender } = render(view("api"));
  const method = await screen.findByRole("textbox", { name: "방식" });
  fireEvent.change(method, { target: { value: " post " } });
  fireEvent.change(screen.getByRole("textbox", { name: "경로" }), { target: { value: " /sync " } });
  fireEvent.change(screen.getByRole("textbox", { name: "최소 상태 코드" }), { target: { value: "403" } });
  await waitFor(() => expect(vi.mocked(getJson).mock.calls.at(-1)?.[0]).toContain("min_status=403"));

  rerender(view("system"));
  fireEvent.change(await screen.findByRole("textbox", { name: "실시간 로그 요청 번호" }), { target: { value: "trace" } });
  await waitFor(() => expect(current().enabled).toBe(true));
  expect(vi.mocked(getJson).mock.calls.at(-1)?.[0]).toContain("request_id=trace");

  rerender(view("api"));
  expect(await screen.findByRole("textbox", { name: "방식" })).toHaveProperty("value", " post ");
  expect(screen.getByRole("textbox", { name: "경로" })).toHaveProperty("value", " /sync ");
  expect(screen.getByRole("textbox", { name: "최소 상태 코드" })).toHaveProperty("value", "403");
  expect(current().enabled).toBe(false);
  await waitFor(() => {
    const url = new URL(vi.mocked(getJson).mock.calls.at(-1)![0], window.location.origin);
    expect(url.pathname).toBe("/v1/ops/calls/inbound");
    expect(Object.fromEntries(url.searchParams)).toMatchObject({ method: "POST", route: "/sync", min_status: "403" });
    expect(url.searchParams.has("request_id")).toBe(false);
  });
});

it("로그 레이아웃에서 권한 거부 직후 스냅샷과 구독을 폐기하고 재확인 뒤 새 위치로 시작한다", async () => {
  const real = await vi.importActual<typeof import("@/api/map-ops-actions")>("@/api/map-ops-actions");
  vi.mocked(readMapAccess).mockImplementation(real.readMapAccess);
  let revision = "a".repeat(64);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, {
    status: 204, headers: { "X-Map-Session-Revision": revision },
  })));
  const snapshot = (id: string) => ({
    data: { items: [{ at: "2026-12-14T09:00:00Z", level: "INFO", source: "system", log_id: id, message: "기록 " + id }] },
    meta: { live_cursor: id, ledger_id: "ledger", request_id: "trace", duration_ms: 1 },
  });
  const caps = { data: { capabilities: ["logs", "live"], topics: ["log.tail"], actions: [] } };
  vi.mocked(getJson).mockResolvedValueOnce(caps).mockResolvedValueOnce(snapshot("12"))
    .mockResolvedValueOnce(caps).mockResolvedValueOnce(snapshot("19"));
  render(<LogsLayout><LogsClient initialTab="system" /></LogsLayout>);
  await screen.findByText("기록 12");
  await waitFor(() => expect(current().enabled).toBe(true));
  act(() => current().onReset(current().subs[0].name, "error:SCOPE_DENIED", vi.fn()));
  expect(screen.queryByText("기록 12")).toBeNull();
  expect(screen.queryByRole("textbox", { name: "실시간 로그 요청 번호" })).toBeNull();
  revision = "b".repeat(64);
  fireEvent.click(await screen.findByRole("button", { name: "세션 다시 확인" }));
  await screen.findByText("기록 19");
  await waitFor(() => expect(current().subs[0]?.since).toBe("19"));
  expect(getJson).toHaveBeenCalledTimes(4);
});

it("잘못된 원장 위치에서는 구독하지 않고 수동 재연결로 새 스냅샷을 읽는다", async () => {
  vi.mocked(getJson)
    .mockResolvedValueOnce({ data: { items: [] }, meta: { live_cursor: "bad", ledger_id: "ledger" } })
    .mockResolvedValueOnce({ data: { items: [] }, meta: { live_cursor: "21", ledger_id: "ledger" } });
  render(<LogsLayout><LogsClient initialTab="system" /></LogsLayout>);
  const reconnect = await screen.findByRole("button", { name: "다시 연결" });
  expect(current().enabled).toBe(false);
  expect(current().subs).toEqual([]);
  fireEvent.click(reconnect);
  await waitFor(() => expect(current().subs[0]?.since).toBe("21"));
  expect(screen.queryByRole("button", { name: "다시 연결" })).toBeNull();
});

it("읽기 전용 호출 탭은 인바운드만 요청하고 상세로 연결하지 않는다", async () => {
  vi.mocked(readMapAccess).mockResolvedValue(rights(["calls"]));
  vi.mocked(getJson).mockResolvedValue({ data: { items: [{
    request_log_id: "r_trace", duration_ms: 1,
    at: "2026-12-14T09:00:00Z", request_id: "trace", method: "GET", route: "/ok", status: 200,
  }] }, meta: {} });
  render(<LogsLayout><LogsClient initialTab="api" /></LogsLayout>);
  await screen.findByText("GET /ok");
  expect(getJson).toHaveBeenCalledTimes(1);
  expect(vi.mocked(getJson).mock.calls[0][0]).toContain("/calls/inbound");
  expect(screen.queryByRole("tab", { name: "로그" })).toBeNull();
  expect(screen.queryByRole("link")).toBeNull();
  expect(current().enabled).toBe(false);
});

it.each([
  <LogsClient key="default" />, <LogsClient key="system" initialTab="system" />,
  <CallDetailPage key="call" />, <LogRequestPage key="request" />,
])("로그 권한이 없으면 직접 주소에서도 조회하지 않는다 %#", async page => {
  vi.mocked(readMapAccess).mockResolvedValue(rights(["calls", "live"]));
  render(<LogsLayout>{page}</LogsLayout>);
  await screen.findByRole("alert");
  expect(getJson).not.toHaveBeenCalled();
  expect(useMapLogLive).not.toHaveBeenCalled();
});

it.each([rights(["logs"]), rights(["logs", "live"], [])])("저장 조회와 tail 권한을 분리한다 %#", async access => {
  vi.mocked(readMapAccess).mockResolvedValue(access);
  vi.mocked(getJson).mockResolvedValue({ data: { items: [] }, meta: { live_cursor: "2", ledger_id: "ledger" } });
  render(<LogsLayout><LogsClient initialTab="system" /></LogsLayout>);
  await waitFor(() => expect(getJson).toHaveBeenCalledOnce());
  expect(current().enabled).toBe(false);
  expect(screen.queryByRole("tab", { name: "API 호출" })).toBeNull();
});

it("로그아웃 뒤 도착한 메뉴 권한과 상세 응답은 다음 화면에 전달하지 않는다", async () => {
  const menu = Promise.withResolvers<ReturnType<typeof rights>>();
  const detail = Promise.withResolvers<unknown>();
  vi.mocked(readMapAccess).mockReturnValueOnce(menu.promise);
  vi.mocked(getJson).mockReturnValueOnce(detail.promise);
  function Menu() {
    return useMenuCapabilities().includes("logs") ? <Link href="/ops/logs">권한 확인</Link> : null;
  }
  render(<><MapMenuSession><Menu /></MapMenuSession><LogsLayout><LogRequestPage /></LogsLayout></>);
  await waitFor(() => expect(getJson).toHaveBeenCalledOnce());
  act(() => invalidateMapOps());
  expect(vi.mocked(getJson).mock.calls[0][1]?.signal?.aborted).toBe(true);
  await act(async () => {
    menu.resolve(rights());
    detail.resolve({ data: { request_id: "trace", items: [{ summary: "이전 기록" }] }, meta: {} });
  });
  expect(screen.queryByRole("link")).toBeNull();
  expect(screen.queryByText("이전 기록")).toBeNull();
});
