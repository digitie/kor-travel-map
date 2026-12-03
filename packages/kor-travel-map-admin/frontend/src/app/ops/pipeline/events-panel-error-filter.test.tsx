// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { usePipelineDagsterRunDetail } from "@/api/pipeline";

import { DagsterRunDetail } from "./events-panel";

vi.mock("@/api/pipeline", async () => ({
  ...(await vi.importActual("@/api/pipeline")),
  usePipelineDagsterRunDetail: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

type Detail = ReturnType<typeof usePipelineDagsterRunDetail>;

const loading = { data: undefined, isLoading: true, isError: false, isFetching: true };

function page(events: object[], hasMore: boolean) {
  return {
    data: {
      data: {
        failure_reason: null,
        events,
        event_cursor: hasMore ? "next" : null,
        event_has_more: hasMore,
      },
    },
    isLoading: false,
    isError: false,
    isFetching: false,
  };
}

const FIRST = page(
  [
    { event_type: "LogMessageEvent", level: "INFO", message: "info line" },
    // level이 ERROR가 아니어도 event type에 FAIL이 있으면 오류다(API `_is_failure_event`).
    {
      event_type: "ExecutionStepFailureEvent",
      dagster_event_type: "STEP_FAILURE",
      level: "INFO",
      message: "step failed",
    },
  ],
  true,
);
const SECOND = page(
  [{ event_type: "LogMessageEvent", level: "DEBUG", message: "debug line" }],
  false,
);

function mockPages(state: { loadingSecond: boolean }) {
  vi.mocked(usePipelineDagsterRunDetail).mockImplementation(
    (_runId, options) =>
      (options?.after
        ? state.loadingSecond
          ? loading
          : SECOND
        : FIRST) as unknown as Detail,
  );
}

it("오류 로그만 보기는 FAIL event type을 오류로 보고, 이벤트 페이지를 넘겨도 유지된다", () => {
  const state = { loadingSecond: true };
  mockPages(state);
  const view = render(<DagsterRunDetail runId="run-1" />);

  fireEvent.click(screen.getByRole("button", { name: "오류 로그만 보기" }));
  expect(screen.getByText("step failed")).toBeTruthy();
  expect(screen.queryByText("info line")).toBeNull();

  // 다음 페이지 로딩 중에는 목록이 언마운트된다 — 필터 상태는 상세가 들고 있어야 한다.
  fireEvent.click(screen.getByRole("button", { name: "다음 이벤트 페이지" }));
  state.loadingSecond = false;
  view.rerender(<DagsterRunDetail runId="run-1" />);

  expect(
    screen.getByRole("button", { name: "오류 로그만 보기" }).getAttribute("aria-pressed"),
  ).toBe("true");
  expect(screen.queryByText("debug line")).toBeNull();
  expect(screen.getByRole("status").textContent).toBe("이 페이지에 오류 로그가 없습니다.");
  expect(view.container.querySelector("ul")).toBeNull();
});

it("다음 페이지가 있으면 빈 상태가 다음 이벤트 페이지를 안내하고, 다른 run으로 바뀌면 필터가 풀린다", () => {
  vi.mocked(usePipelineDagsterRunDetail).mockImplementation(
    () =>
      page(
        [{ event_type: "LogMessageEvent", level: "INFO", message: "only info" }],
        true,
      ) as unknown as Detail,
  );
  const view = render(<DagsterRunDetail runId="run-1" />);
  fireEvent.click(screen.getByRole("button", { name: "오류 로그만 보기" }));
  expect(screen.getByRole("status").textContent).toBe(
    "이 페이지(50건)에 오류 로그가 없습니다. 다음 이벤트 페이지를 확인하세요.",
  );

  view.rerender(<DagsterRunDetail runId="run-2" />);
  expect(
    screen.getByRole("button", { name: "오류 로그만 보기" }).getAttribute("aria-pressed"),
  ).toBe("false");
  expect(screen.getByText("only info")).toBeTruthy();
});
