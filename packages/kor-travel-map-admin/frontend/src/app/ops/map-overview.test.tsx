// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { MapOverview } from "./map-overview";

const overview = vi.hoisted(() => vi.fn());
vi.mock("@/api/pipeline", () => ({ usePipelineOverview: overview }));
afterEach(cleanup);

it.each(["ok", "unavailable"])(
  "Dagster %s일 때 표본과 독립 원장을 구분한다",
  (status) => {
    overview.mockReturnValue({
      data: {
        data: {
          checked_at: "2026-12-13T12:00:00Z",
          dagster: { status, recent_runs: [], schedule_count: 0, sensor_count: 0 },
          failed_operations_24h: 3,
        },
        meta: {},
      },
    });
    render(<MapOverview />);
    expect(screen.getByText("대기열").parentElement?.textContent).toContain(
      status === "ok" ? "0" : "확인 불가",
    );
    expect(screen.getByText("24시간 실패").parentElement?.textContent).toContain("3");
    expect(screen.queryByText("지연된 스케줄")).toBeNull();
  },
);
