// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { loadTimeline, timelineLinks } from "@/app/ops/logs/console";
import { MapOpsSession } from "@/components/map-ops-session";
import { publishAdminLogout, subscribeAdminLogout } from "@/lib/admin-auth-events";

import { usePipelineOverview } from "./pipeline";
import { getJson } from "./client";
import { mapCalls, mapOps } from "./map-ops";

vi.mock("./client", async importOriginal => ({
  ...(await importOriginal<typeof import("./client")>()),
  getJson: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});

const signal = new AbortController().signal;
const meta = { duration_ms: 1, request_id: "map-test" };

it("잘못된 최소 상태를 무필터 조회로 바꾸지 않는다", async () => {
  for (const invalid of ["0", "99", "600", "4x0", "1000"]) {
    expect(mapCalls("", "", invalid)).toBeNull();
  }
  expect(getJson).not.toHaveBeenCalled();
  vi.mocked(getJson).mockResolvedValueOnce({ data: { items: [{
    request_log_id: "r", request_id: "request", at: "2026-12-14T09:00:00Z", method: "GET",
    route: "/test?private=value", status: 500, duration_ms: 3, actor: "private", client: "internal",
  }] }, meta });
  const calls = mapCalls("GET", "/test", "500");
  const page = await calls?.fetchInbound?.({ cursor: "after", pageSize: 20, filters: {} }, signal);
  expect(getJson).toHaveBeenCalledWith(
    "/v1/ops/calls/inbound?page_size=20&cursor=after&method=GET&route=%2Ftest&min_status=500",
    { signal },
  );
  expect(page?.items[0]?.route).toBe("/test");
  expect(page?.items[0]).not.toHaveProperty("actor");
  expect(page?.items[0]).not.toHaveProperty("client");
});

it("Map 상관 ID와 요청 행을 연결하고 다른 앱의 호출 링크와 다른 요청 응답을 거부한다", async () => {
  const id = "map.trace:15";
  const ref = "c_" + "a".repeat(32);
  const call = { app: "map", kind: "call" as const, ref, at: "2026-12-14T09:00:00Z", summary: "call" };
  vi.mocked(getJson).mockResolvedValue({ data: { request_id: id, items: [
    { ...call, kind: "request", ref: "row-id" }, call,
  ] }, meta });
  expect((await loadTimeline(id, signal)).data.items[0]?.ref).toBe(id);
  expect(timelineLinks.refHref?.(call)).toBe("/ops/logs/calls/" + ref);
  expect(timelineLinks.refHref?.({ ...call, app: "geo" })).toBeUndefined();
  expect(timelineLinks.refHref?.({ ...call, ref: "../unsafe" })).toBeUndefined();
  await expect(loadTimeline("other", signal)).rejects.toThrow();
  await expect(loadTimeline("..", signal)).rejects.toThrow();
  expect(getJson).toHaveBeenCalledTimes(2);
});

it.each([401, 403])("조회 거절 %i는 현재 탭의 운영 화면만 폐기한다", async status => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 204, headers: { "X-Map-Session-Revision": "a".repeat(64) } })));
  vi.mocked(getJson).mockRejectedValue({ status });
  const logout = vi.fn();
  const stop = subscribeAdminLogout(logout);
  try {
    render(<MapOpsSession><div>이전 운영 기록</div></MapOpsSession>);
    await screen.findByText("이전 운영 기록");
    await act(async () => {
      await expect(mapOps.read(signal, "/logs")).rejects.toMatchObject({ status });
    });
    expect(screen.queryByText("이전 운영 기록")).toBeNull();
    expect(screen.getByRole("alert").textContent).toContain("세션 또는 권한");
    expect(logout).not.toHaveBeenCalled();
    act(() => publishAdminLogout());
    expect(logout).toHaveBeenCalledTimes(1);
  } finally {
    stop();
  }
});

function PipelineSample() {
  const { data } = usePipelineOverview();
  return <span>{data?.meta.request_id ?? "조회 중"}</span>;
}

it("페이지가 돌아올 때 세션이 바뀌면 이전 개요 캐시를 버리고 403을 재시도하지 않는다", async () => {
  let revision = "a".repeat(64);
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, {
    status: 204, headers: { "X-Map-Session-Revision": revision },
  })));
  let rejectRead!: (error: Error) => void;
  vi.mocked(getJson)
    .mockResolvedValueOnce({ meta: { request_id: "old-request" } })
    .mockImplementationOnce(() => new Promise((_, reject) => { rejectRead = reject; }));
  render(<MapOpsSession><PipelineSample /></MapOpsSession>);
  await screen.findByText("old-request");
  revision = "b".repeat(64);
  fireEvent(window, new Event("focus"));
  await waitFor(() => expect(getJson).toHaveBeenCalledTimes(2));
  expect(screen.queryByText("old-request")).toBeNull();
  act(() => rejectRead(Object.assign(new Error("거절"), { status: 403 })));
  await screen.findByRole("alert");
  expect(getJson).toHaveBeenCalledTimes(2);
});
