// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";

import { getJson } from "@/api/client";
import { CommonDagsterPanel } from "./common-dagster-panel";

vi.mock("@/api/client", async importOriginal => ({
  ...(await importOriginal<typeof import("@/api/client")>()),
  getJson: vi.fn(),
}));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it("HTTP 200 degraded 조회가 마지막 정상 실행을 지우지 않는다", async () => {
  const checkedAt = "2026-10-05T00:00:00Z";
  vi.mocked(getJson)
    .mockResolvedValueOnce({
      data: {
        status: "ok",
        checked_at: checkedAt,
        dagster_url: "http://dagster.test",
        repositories: [],
        recent_runs: [
          {
            run_id: "old-active",
            job_name: "map_hanging_job",
            status: "STARTED",
            start_time: 1,
            end_time: null,
            tags: { "dagster/max_runtime": "120" },
          },
        ],
      },
    })
    .mockResolvedValue({
      data: { status: "unavailable", recent_runs: [], repositories: [] },
    });
  const cache = new QueryClient();
  render(
    <QueryClientProvider client={cache}>
      <CommonDagsterPanel />
    </QueryClientProvider>,
  );
  await screen.findByText("map_hanging_job");
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  await waitFor(
    () =>
      expect(
        screen.getByText(/Dagster 연결을 확인하지 못했습니다/),
      ).toBeTruthy(),
    { timeout: 5000 },
  );
  expect(screen.getByText("map_hanging_job")).toBeTruthy();
  expect(screen.getAllByText(/정체 의심/).length).toBeGreaterThan(0);
  cache.clear();
});

it("선택한 실패 run의 원인과 다음 로그 페이지를 기존 조회로 표시한다", async () => {
  vi.mocked(getJson).mockResolvedValueOnce({
    data: {
      status: "ok",
      checked_at: "2026-10-05T00:00:00Z",
      dagster_url: "http://dagster.test",
      repositories: [],
      recent_runs: [
        {
          run_id: "failed-run",
          job_name: "map_failed_job",
          status: "FAILURE",
          start_time: 1,
          end_time: 2,
          tags: {},
        },
      ],
    },
  });
  vi.mocked(getJson).mockImplementation(async path => {
    const more = !path.includes("after=next");
    return {
      data: {
        status: "ok",
        failure_reason: "fixture failure",
        events: [{ event_type: "MessageEvent", message: more ? "first event" : "second event" }],
        event_cursor: more ? "next" : null,
        event_has_more: more,
      },
    };
  });
  const cache = new QueryClient();
  render(
    <QueryClientProvider client={cache}>
      <CommonDagsterPanel />
    </QueryClientProvider>,
  );
  const select = await screen.findByRole("button", {
    name: "실행 상세: map_failed_job, failed-run",
  });
  // 고르기 전의 상세 칸은 빈 카드가 아니다.
  const hint = "실행을 고르면 여기에 상세가 보입니다.";
  expect(screen.getByRole("region", { name: "선택한 실행 상세" }).textContent).toBe(hint);
  expect(getJson).toHaveBeenCalledTimes(1);
  fireEvent.click(select);
  await screen.findByText("fixture failure");
  expect(screen.queryByText(hint)).toBeNull();
  expect(screen.getByText("first event")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "다음 로그 페이지" }));
  await screen.findByText("second event");
  expect(getJson).toHaveBeenLastCalledWith(
    "/v1/ops/pipeline/dagster-runs/failed-run?page_size=50&after=next",
    { signal: expect.anything() },
  );
  fireEvent.click(select);
  expect(screen.queryByText("fixture failure")).toBeNull();
  cache.clear();
});

it("검색으로 선택한 행이 숨겨져도 상세의 작업과 실행 소속을 명시한다", async () => {
  vi.mocked(getJson).mockResolvedValueOnce({
    data: {
      status: "ok",
      checked_at: "2026-10-05T00:00:00Z",
      dagster_url: "http://dagster.test",
      repositories: [],
      recent_runs: [
        {
          run_id: "run-alpha",
          job_name: "job_alpha",
          status: "FAILURE",
          tags: { "dagster/max_runtime": "120" },
        },
        {
          run_id: "run-beta",
          job_name: "job_beta",
          status: "SUCCESS",
          tags: {},
        },
      ],
    },
  });
  vi.mocked(getJson).mockResolvedValueOnce({
    data: {
      status: "ok",
      failure_reason: "Worker 실패",
      events: [],
      event_has_more: false,
    },
  });
  const cache = new QueryClient();
  render(
    <QueryClientProvider client={cache}>
      <CommonDagsterPanel />
    </QueryClientProvider>,
  );
  fireEvent.click(
    await screen.findByRole("button", {
      name: "실행 상세: job_alpha, run-alpha",
    }),
  );
  await screen.findByText("Worker 실패");
  fireEvent.change(screen.getByRole("textbox", { name: "실행 검색" }), {
    target: { value: "job_beta" },
  });
  expect(
    screen.queryByRole("button", { name: "실행 상세: job_alpha, run-alpha" }),
  ).toBeNull();
  expect(
    screen.getByRole("button", { name: "실행 상세: job_beta, run-beta" }),
  ).toBeTruthy();
  const detail = screen.getByTestId("map-selected-run-detail");
  expect(detail.textContent).toContain("job_alpha");
  expect(detail.textContent).toContain("run-alpha");
  expect(detail.textContent).toContain("FAILURE");
  expect(detail.textContent).toContain("120초");
  expect(detail.textContent).not.toContain("job_beta");
  cache.clear();
});

it.each([401, 403])("HTTP %i 거절 때 정상 표와 선택된 실행 상세를 버리고 자동 재시도하지 않는다", async status => {
  vi.mocked(getJson)
    .mockResolvedValueOnce({
      data: {
        status: "ok",
        checked_at: "2026-10-05T00:00:00Z",
        dagster_url: "http://dagster.test",
        repositories: [],
        recent_runs: [{ run_id: "run-private", job_name: "private_job", status: "FAILURE", tags: {} }],
      },
    })
    .mockResolvedValueOnce({ data: { status: "ok", events: [], failure_reason: "private failure" } })
    .mockRejectedValue({ status, message: "private backend response" });
  const cache = new QueryClient();
  render(<QueryClientProvider client={cache}><CommonDagsterPanel /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "실행 상세: private_job, run-private" }));
  await screen.findByText("private failure");
  fireEvent.click(screen.getByRole("button", { name: "새로고침" }));
  await screen.findByText("Dagster 조회 권한을 확인하세요.");
  expect(screen.queryByText(/private/)).toBeNull();
  expect(screen.queryByTestId("map-selected-run-detail")).toBeNull();
  expect(getJson).toHaveBeenCalledTimes(3);
  cache.clear();
});
