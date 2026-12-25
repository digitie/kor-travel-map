"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { OpsDashboard, opsStatus } from "@kor-travel/ui/ops";
import { useState } from "react";
import { failureMessage } from "@/api/error-message";
import { usePipelineOverview } from "@/api/pipeline";
import { MAP_OPS_ROUTES } from "@/lib/admin-nav";

export function MapOverview() {
  const { data: response, error, isError, refetch } = usePipelineOverview();
  const [search, setSearch] = useState("");
  if (isError)
    return (
      <p role="alert">
        {failureMessage("운영 개요를 불러오지 못했습니다.", error)}{" "}
        <button onClick={() => void refetch()}>다시 시도</button>
      </p>
    );
  if (!response) return <p role="status">운영 개요를 불러오는 중입니다.</p>;

  const { data, meta } = response;
  const dagster = data.dagster;
  const available = dagster.status === "ok";
  const sample = available ? dagster.recent_runs : undefined;
  const running = sample?.filter((run) => run.status === "STARTED");
  const label = search ? "검색 결과" : "최근 실행 표본";
  const rows = sample
    ?.filter(
      (run) => run.job_name?.toLowerCase().includes(search.toLowerCase()) || !search,
    )
    .map((run) => ({
      id: run.run_id,
      job: run.job_name || "작업 미확인",
      href: MAP_OPS_ROUTES.dagster + "?run=" + encodeURIComponent(run.run_id),
      at: run.start_time == null ? null : new Date(run.start_time * 1000).toISOString(),
      status: opsStatus("run", run.status),
      state: run.status,
      elapsedMs:
        run.start_time == null
          ? null
          : Math.max(0, Date.parse(data.checked_at) - run.start_time * 1000),
      end: run.end_time == null ? null : new Date(run.end_time * 1000).toISOString(),
    }));

  return (
    <OpsDashboard
      meta={{
        ...meta,
        page: undefined,
        generated_at: data.checked_at,
        sources: [
          {
            name: "Dagster",
            checked_at: data.checked_at,
            status: available ? "ok" : "unavailable",
          },
        ],
      }}
      sources={{ failed24h: [] }}
      refreshLabel="30초마다 갱신"
      search={{ label: "최근 실행 표본에서 작업명 검색", submit: setSearch }}
      summary={{
        running: {
          value: running?.length ?? null,
          note: "최근 실행 표본 내",
          href: MAP_OPS_ROUTES.dagster,
        },
        queued: {
          value: sample?.filter((run) => run.status === "QUEUED").length ?? null,
          note: "최근 실행 표본 내",
        },
        failed24h: {
          value: data.failed_operations_24h,
          note: "Map 최상위 작업 기준",
          href: "/ops/pipeline",
        },
      }}
      runLabel={label + " · 실행 중"}
      runs={rows?.filter((run) => run.state === "STARTED") ?? null}
      failureLabel={label + " · 실패"}
      failures={
        rows
          ?.filter((run) => run.state === "FAILURE")
          .map((run) => ({ ...run, at: run.end })) ?? null
      }
      app={
        available
          ? {
              name: "Map",
              status: { label: "Dagster 조회 성공", tone: "success" },
              schedules: String(dagster.schedule_count),
              sensors: String(dagster.sensor_count),
              href: MAP_OPS_ROUTES.dagster,
            }
          : null
      }
    />
  );
}
