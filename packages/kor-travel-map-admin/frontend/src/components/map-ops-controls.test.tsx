// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { MapFailures } from "@/app/ops/failures/map-failures";
import { MapRunControls, MapScheduleBoard } from "./map-dagster-controls";
import { MapControlSession, MapOpsLinks, useMapControls } from "./map-ops-controls";

const at = "2026-12-14T12:00:00+09:00";
const signature = "v1:123456abcdef";
const ack = { action: "failure.ack", tier: 0 };
const failure = {
  signature, state: "open", reason: "STEP_FAILURE", job_keys: ["map:job"], last_run_id: "run-a",
  first_seen_at: at, last_seen_at: at, count_24h: 1, count_total: 2,
  ack: null, delivery: null, mute_until: null, error_class: null, sqlstate: null, step_key: null,
  upstream: null, allowed_actions: [ack, { action: "failure.mute", tier: 2 }],
};
const run = {
  run: {
    run_id: "run-a", status: "STARTED", job_key: "map:job", tags: {}, started_at: at,
    ended_at: null, created_at: at, trigger: null, process: null, elapsed_ms: 10, attempt: null,
    parent_run_id: null, root_run_id: null, max_runtime_ms: null,
  },
  allowed_actions: [
    { action: "run.cancel", tier: 2, disabled_reason: "PIPELINE_CANCEL_REQUIRED" },
    { action: "run.force_terminate", tier: 3, confirm_phrase: "run-a" },
  ],
  steps: [], stall: null, failure: null, signature: null,
};
const schedule = {
  code_location: "map", kind: "schedule", name: "daily", status: "STOPPED", default_status: null,
  flags: { override: false, overdue: false }, holds: [], last_tick: null, next_tick_at: null,
  job_key: null, src_ver: "one", allowed_actions: [{ action: "schedule.start", tier: 1 }],
};
const sensor = {
  ...schedule, kind: "sensor", name: "monitor", allowed_actions: [{ action: "sensor.start", tier: 1 }],
};

function setup(children: ReactNode, actions: string[] = ["failure.ack"], session = 204) {
  const config = {
    session, revision: "a".repeat(64), capabilities: ["failures", "dagster"], actions, denial: 0,
    schedules: [schedule, sensor], detail: failure, run,
  };
  const commands = vi.fn<(path: string, init: RequestInit) => Promise<Response>>(async () =>
    config.denial ? new Response(null, { status: config.denial }) : Response.json({ data: { result: "accepted" } }));
  const request = vi.fn(async (path: string, init: RequestInit) => {
    if (path === "/api/auth/session") return new Response(null, {
      status: config.session, headers: { "X-Map-Session-Revision": config.revision },
    });
    const { pathname, searchParams } = new URL(path, "https://local.invalid");
    const response = (data: unknown, next_cursor: string | null = null) => Response.json({
      data, meta: { request_id: "map", duration_ms: 1, generated_at: at, page: { next_cursor } },
    });
    switch (pathname) {
      case "/api/proxy/v1/ops/capabilities":
        return response({ capabilities: config.capabilities, actions: config.actions, topics: [] });
      case "/api/proxy/v1/ops/failures":
        if (!searchParams.has("cursor")) return response({ items: [failure] }, "c:2");
        return searchParams.get("cursor") === "c:2" ? response({ items: [] }, "c:3") : response({ items: [] });
      case "/api/proxy/v1/ops/failures/" + encodeURIComponent(signature): return response(config.detail);
      case "/api/proxy/v1/ops/dagster/runs/run-a": return response(config.run);
      case "/api/proxy/v1/ops/dagster/schedules": return response({ items: config.schedules });
      default: return commands(path, init);
    }
  });
  vi.stubGlobal("fetch", request);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <MapControlSession><MapOpsLinks />{children}</MapControlSession>
    </QueryClientProvider>,
  );
  return { config, request, commands };
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  // 동작 상태 저장소는 확정 전 의도를 sessionStorage에 남긴다(parity G3) — 시험끼리 섞이지 않게 비운다.
  window.sessionStorage.clear();
});

it("확정 전 동작 의도는 탭 sessionStorage에 남는다(새로고침 뒤 같은 키로만 재전송)", async () => {
  const { config } = setup(<MapFailures signature={signature} />);
  config.denial = 403;
  fireEvent.click(await screen.findByRole("button", { name: "확인 처리" }));
  await screen.findByText(/세션 또는 권한/);
  expect(Object.keys(window.sessionStorage).some(key => key.length > 0)).toBe(true);
});

it("실패함은 서버 커서와 상세·실행 링크를 쓰고 승인된 확인만 Map 대상에 보낸다", async () => {
  const { request, commands } = setup(<MapFailures />);
  expect((await screen.findByRole("link", { name: signature })).getAttribute("href"))
    .toBe("/ops/failures?signature=v1%3A123456abcdef");
  expect(screen.getByRole("link", { name: "마지막 실패 실행" }).getAttribute("href")).toBe("/ops/dagster?run=run-a");
  expect(screen.queryByRole("button", { name: "음소거" })).toBeNull();
  const memo = screen.getByLabelText<HTMLInputElement>("확인 메모(선택)");
  fireEvent.change(memo, { target: { value: "점검 완료" } });
  await waitFor(() => expect(memo.value).toBe("점검 완료"));
  fireEvent.click(screen.getByRole("button", { name: "확인 처리" }));
  await waitFor(() => expect(commands).toHaveBeenCalledTimes(1));
  const [path, init] = commands.mock.calls[0];
  expect(path).toBe("/api/proxy/v1/ops/actions");
  expect(init.method).toBe("POST");
  expect(new Headers(init.headers).get("Idempotency-Key")).toMatch(/^[a-f0-9-]{36}$/);
  expect(JSON.parse(String(init.body))).toMatchObject({
    action: "failure.ack", target: { kind: "failure", id: signature }, params: { memo: "점검 완료" },
  });
  await waitFor(() => expect(request.mock.calls.filter(([url]) => url.includes("/failures?"))).toHaveLength(2));
  fireEvent.click(screen.getByRole("button", { name: /다음/ }));
  await waitFor(() => expect(request.mock.calls.some(([url]) => url.includes("cursor=c%3A2"))).toBe(true));
});

it("조회 전용 역할은 행이 동작을 제공해도 확인·취소·센서 명령을 표시하지 않는다", async () => {
  const { commands } = setup(<><MapFailures signature={signature} /><MapRunControls runId="run-a" /><MapScheduleBoard /></>, []);
  await screen.findByText(signature);
  await screen.findByText("run-a", { selector: "code" });
  await screen.findByText("monitor");
  expect(document.querySelector("[data-slot=ops-action]")).toBeNull();
  expect(commands).not.toHaveBeenCalled();
});

it("기능이 없으면 링크와 조회를 모두 막는다", async () => {
  const { config, request } = setup(<><MapFailures /><MapRunControls runId="run-a" /><MapScheduleBoard /></>);
  config.capabilities = [];
  await screen.findByText("실패 알림 조회 권한을 확인하세요.");
  expect(request.mock.calls.map(([url]) => url)).toEqual(["/api/auth/session", "/api/proxy/v1/ops/capabilities"]);
  expect(screen.queryByRole("link")).toBeNull();
});

it("도메인 취소 제한을 보존하고 허용된 스케줄·센서만 표시한다", async () => {
  const { commands } = setup(<><MapRunControls runId="run-a" /><MapScheduleBoard /></>,
    ["run.cancel", "sensor.start", "schedule.start", "schedule.stop"]);
  expect((await screen.findByRole("button", { name: "실행 취소" })).hasAttribute("disabled")).toBe(true);
  await screen.findByRole("button", { name: "스케줄 켜기" });
  await screen.findByRole("button", { name: "센서 켜기" });
  expect(screen.queryByRole("button", { name: "강제 종료" })).toBeNull();
  expect(screen.queryByRole("button", { name: "스케줄 끄기" })).toBeNull();
  expect(commands).not.toHaveBeenCalled();
});

it("화면을 연 뒤 정책이 꺼져 409로 막히면 목록을 다시 읽어 한국어 안내를 보인다", async () => {
  const { config, commands } = setup(<MapScheduleBoard />, ["schedule.start"]);
  const note = "갱신 정책이 꺼진 자료라 시작하거나 바로 실행할 수 없습니다.";
  commands.mockImplementation(async () => {
    config.schedules = [{
      ...schedule, src_ver: "two", cron: "0 5 1 * *", note,
      allowed_actions: [{ action: "schedule.start", tier: 1, disabled_reason: "POLICY_DISABLED" }],
    } as typeof schedule];
    return Response.json({ result: "blocked", code: "POLICY_DISABLED" }, { status: 409 });
  });
  fireEvent.click(await screen.findByRole("button", { name: "스케줄 켜기" }));
  fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: /켜기|실행|확인/ }));
  await screen.findByText(note);
  expect(screen.getByRole("button", { name: "스케줄 켜기" }).hasAttribute("disabled")).toBe(true);
  expect(commands).toHaveBeenCalledTimes(1);
});

it.each(["session", "revision", "actions"])("전송 직전 %s 권한 회수 시 동작 요청 없이 화면을 폐기한다", async field => {
  const { config, commands } = setup(<MapFailures signature={signature} />);
  const button = await screen.findByRole("button", { name: "확인 처리" });
  if (field === "session") config.session = 401;
  else if (field === "revision") config.revision = "b".repeat(64);
  else config.actions = [];
  fireEvent.click(button);
  await screen.findByText(/세션 또는 권한/);
  expect(screen.queryByText(signature)).toBeNull();
  expect(commands).not.toHaveBeenCalled();
});

it("동작 API의 403도 세션 경계에서 처리한다", async () => {
  const { config, commands } = setup(<MapFailures signature={signature} />);
  config.denial = 403;
  fireEvent.click(await screen.findByRole("button", { name: "확인 처리" }));
  await screen.findByText(/세션 또는 권한/);
  expect(commands).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(signature)).toBeNull();
});

it("다른 실행·서명의 응답과 이름이 겹치는 스케줄에는 동작을 연결하지 않는다", async () => {
  const { config, commands } = setup(
    <><MapFailures signature={signature} /><MapRunControls runId="run-a" /><MapScheduleBoard /></>,
    ["failure.ack", "run.cancel", "schedule.start"],
  );
  config.detail = { ...failure, signature: "other" };
  config.run = { ...run, run: { ...run.run, run_id: "other" } };
  config.schedules = [schedule, { ...schedule, code_location: "other" }];
  await screen.findByText("실패 상세를 불러오지 못했습니다.");
  await screen.findByText("실행 상세를 불러오지 못했습니다.");
  expect(await screen.findAllByText("daily")).toHaveLength(2);
  expect(document.querySelector("[data-slot=ops-action]")).toBeNull();
  expect(commands).not.toHaveBeenCalled();
});

it("마지막 tick이 비어 있으면 스케줄과 센서의 조회 범위를 구분해 표시한다", async () => {
  const { config } = setup(<MapScheduleBoard />, []);
  config.schedules = [schedule, sensor].map(item => ({ ...item, status: "RUNNING" }));
  const board = within(await screen.findByRole("region", { name: "스케줄·센서 조회" }));
  await board.findByText("daily");
  const tickColumn = board.getAllByRole("columnheader").findIndex(header => header.textContent === "마지막 tick");
  expect(tickColumn).toBeGreaterThanOrEqual(0);
  for (const name of ["daily", "monitor"]) {
    const row = board.getByRole("row", { name: new RegExp(name) });
    expect(within(row).getAllByRole("cell")[tickColumn].textContent).toBe("—");
  }
  expect(board.getByText(/스케줄 최근 2일 tick 없음 · 센서 최근 1시간 tick 없음/)).toBeTruthy();
});

it("센서 확인창을 연 채 역할이 바뀌면 창을 닫고 읽기 전용으로 다시 조회한다", async () => {
  const { config, commands, request } = setup(<MapScheduleBoard />, ["sensor.start"]);
  fireEvent.click(await screen.findByRole("button", { name: "센서 켜기" }));
  await screen.findByRole("alertdialog");
  config.actions = [];
  fireEvent(window, new Event("focus"));
  await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
  await screen.findByText("monitor");
  expect(screen.queryByRole("button", { name: "센서 켜기" })).toBeNull();
  expect(request.mock.calls.filter(([url]) => url.endsWith("/dagster/schedules"))).toHaveLength(2);
  expect(commands).not.toHaveBeenCalled();
});

it.each([
  ["센서 켜기", "sensor.start", "sensor", "monitor"],
  ["스케줄 켜기", "schedule.start", "schedule", "daily"],
])("%s 확인 뒤 원래 대상과 키로 결과를 조회한다", async (label, action, kind, id) => {
  const { commands } = setup(<MapScheduleBoard />, [action]);
  commands.mockResolvedValueOnce(Response.json({ data: { result: "unknown" } }));
  fireEvent.click(await screen.findByRole("button", { name: label }));
  const dialog = await screen.findByRole("alertdialog");
  expect(commands).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: label }));
  const check = await screen.findByRole("button", { name: "결과 확인" });
  const [, init] = commands.mock.calls[0];
  expect(JSON.parse(String(init.body))).toMatchObject({ action, target: { kind, id } });
  const key = new Headers(init.headers).get("Idempotency-Key");
  fireEvent.click(check);
  await waitFor(() => expect(commands).toHaveBeenCalledTimes(2));
  expect(commands.mock.calls[1][0]).toBe("/api/proxy/v1/ops/actions/" + key);
  expect(commands.mock.calls[1][1].method).toBeUndefined();
});

it("세션 거절 시 기능과 운영 데이터를 요청하지 않는다", async () => {
  const { request, commands } = setup(<MapFailures />, [], 401);
  await screen.findByText(/세션 또는 권한/);
  expect(request.mock.calls.map(([url]) => url)).toEqual(["/api/auth/session"]);
  expect(commands).not.toHaveBeenCalled();
});

it("실행 강제 종료는 서버 확인 문구와 사유가 일치한 뒤에만 선택한 실행으로 보낸다", async () => {
  const { commands } = setup(<MapRunControls runId="run-a" />, ["run.force_terminate"]);
  fireEvent.click(await screen.findByRole("button", { name: "강제 종료" }));
  const dialog = within(await screen.findByRole("alertdialog"));
  const confirm = dialog.getByRole("button", { name: "강제 종료" });
  fireEvent.change(dialog.getByLabelText(/사유/), { target: { value: "작업 정체 확인" } });
  fireEvent.change(dialog.getByLabelText("확인 문구"), { target: { value: "run-b" } });
  expect(confirm.hasAttribute("disabled")).toBe(true);
  expect(commands).not.toHaveBeenCalled();
  fireEvent.change(dialog.getByLabelText("확인 문구"), { target: { value: "run-a" } });
  fireEvent.click(confirm);
  await waitFor(() => expect(commands).toHaveBeenCalledTimes(1));
  expect(JSON.parse(String(commands.mock.calls[0][1].body))).toMatchObject({
    action: "run.force_terminate", target: { kind: "run", id: "run-a" },
    reason: "작업 정체 확인", confirm_text: "run-a",
  });
});

it("빈 쪽에서도 다음 커서를 따르고 크기나 필터를 바꾸면 첫 쪽으로 돌아간다", async () => {
  const { request } = setup(<MapFailures />);
  const latest = () => new URL(request.mock.calls.filter(([url]) => url.includes("/failures?"))
    .at(-1)![0], "https://local.invalid").searchParams;
  await screen.findByRole("link", { name: signature });
  fireEvent.click(screen.getByRole("button", { name: /다음/ }));
  await waitFor(() => expect(screen.queryByRole("link", { name: signature })).toBeNull());
  expect(latest().get("cursor")).toBe("c:2");
  fireEvent.click(await screen.findByRole("button", { name: /다음/ }));
  await waitFor(() => expect(latest().get("cursor")).toBe("c:3"));
  fireEvent.change(await screen.findByLabelText("쪽 크기"), { target: { value: "20" } });
  await screen.findByRole("link", { name: signature });
  expect(latest().get("page_size")).toBe("20");
  expect(latest().has("cursor")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: /다음/ }));
  await waitFor(() => expect(latest().get("cursor")).toBe("c:2"));
  fireEvent.click(await screen.findByRole("switch", { name: "사람이 한 취소 포함" }));
  await waitFor(() => expect(latest().has("include_canceled")).toBe(true));
  expect(latest().get("page_size")).toBe("20");
  expect(latest().has("cursor")).toBe(false);
});

it("동작 처리기는 refresh가 바뀌어도 같은 참조다 — 공용 표 열 memo가 깨지면 열린 확인 대화가 닫힌다", () => {
  const access = { capabilities: new Set<string>(), topics: new Set<string>(), actions: new Set<string>(), revision: "r" };
  const { result, rerender } = renderHook(({ refresh }) => useMapControls(access, refresh), {
    initialProps: { refresh: () => undefined },
  });
  const first = result.current;
  rerender({ refresh: () => undefined });
  expect(result.current.actions).toBe(first.actions);
  expect(result.current).toBe(first);
});
