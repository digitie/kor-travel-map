// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { getJson } from "@/api/client";

import { DagsterRunDetail } from "./events-panel";

vi.mock("@/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  getJson: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

function page(events: object[], hasMore: boolean) {
  return {
    data: {
      status: "ok",
      failure_reason: null,
      events,
      event_cursor: hasMore ? "next" : null,
      event_has_more: hasMore,
    },
  };
}

const info = { event_type: "LogMessageEvent", level: "INFO", message: "info line" };

it("오류 로그만 보기는 FAIL event type을 오류로 보고, 로그 페이지를 넘겨도 유지된다", async () => {
  const first = page([info, {
    event_type: "ExecutionStepFailureEvent",
    dagster_event_type: "STEP_FAILURE",
    level: "INFO",
    message: "step failed",
  }], true);
  vi.mocked(getJson)
    .mockResolvedValueOnce(first)
    .mockResolvedValueOnce(page([{ ...info, message: "debug line" }], false))
    .mockResolvedValueOnce(first);
  render(<DagsterRunDetail runId="run-1" />);

  fireEvent.click(await screen.findByRole("button", { name: "오류 로그만 보기" }));
  expect(screen.getByText("step failed")).toBeTruthy();
  expect(screen.queryByText("info line")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "다음 로그 페이지" }));
  await screen.findByText("이 페이지에 오류 로그가 없습니다.");
  expect(screen.getByRole("button", { name: "오류 로그만 보기" }).getAttribute("aria-pressed")).toBe("true");
  expect(screen.queryByText("debug line")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "첫 로그 페이지" }));
  await screen.findByText("step failed");
  expect(screen.queryByText("info line")).toBeNull();
});

it("다른 실행으로 바뀌면 오류 필터와 커서를 함께 초기화한다", async () => {
  vi.mocked(getJson)
    .mockResolvedValueOnce(page([info], true))
    .mockResolvedValueOnce(page([info], false))
    .mockResolvedValueOnce(page([info], false));
  const view = render(<DagsterRunDetail runId="run-1" />);
  fireEvent.click(await screen.findByRole("button", { name: "오류 로그만 보기" }));
  expect(screen.getByRole("status").textContent).toBe(
    "이 페이지(50건)에 오류 로그가 없습니다. 다음 로그 페이지를 확인하세요.",
  );
  fireEvent.click(screen.getByRole("button", { name: "다음 로그 페이지" }));
  await screen.findByText("이 페이지에 오류 로그가 없습니다.");
  view.rerender(<DagsterRunDetail runId="run-2" />);
  await screen.findByText("info line");
  expect(screen.getByRole("button", { name: "오류 로그만 보기" }).getAttribute("aria-pressed")).toBe("false");
  expect(getJson).toHaveBeenLastCalledWith("/v1/ops/pipeline/dagster-runs/run-2?page_size=50", { signal: expect.anything() });
});

it("같은 커서의 반복 응답을 거부하고 실패 원문은 노출하지 않는다", async () => {
  vi.mocked(getJson).mockResolvedValue(page([info], true));
  render(<DagsterRunDetail runId="run-1" />);
  fireEvent.click(await screen.findByRole("button", { name: "다음 로그 페이지" }));
  await screen.findByText("Dagster run 상세 호출 실패");
  expect(screen.queryByText("info line")).toBeNull();
  expect(screen.queryByText("다음 로그 페이지")).toBeNull();
});
