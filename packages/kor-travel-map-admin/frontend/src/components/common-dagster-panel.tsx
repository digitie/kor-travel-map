"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { DagsterOperations } from "@kor-travel/ui/dagster-operations";
import type { DagsterSnapshot } from "@kor-travel/ui/dagster-model";

import { isOpsAccessDenied, OpsListError } from "@kor-travel/ui/ops";

import { failureMessage } from "@/api/error-message";
import { DagsterRunDetail } from "@/app/ops/pipeline/events-panel";
import { MapRunControls } from "@/components/map-dagster-controls";
import { MapOpsLinks } from "@/components/map-ops-controls";
import { mapOps } from "@/api/map-ops";
import type { components } from "@/api/types";
import {
  lastTickOrWindowNotice,
  SCHEDULE_TICK_WINDOW_LABEL,
  SENSOR_TICK_WINDOW_LABEL,
} from "@/lib/dagster-tick-window";

type Summary = components["schemas"]["DagsterSummaryResponse"];

function toDagsterSnapshot(data: Summary["data"]): DagsterSnapshot {
  return {
    checkedAt: data.checked_at,
    repositories: data.repositories.map(repository => ({
      name: repository.name, locationName: repository.location_name,
      jobs: repository.jobs.map(job => job.name),
      assets: repository.asset_groups.flatMap(group => group.assets), assetCount: repository.asset_count,
      schedules: repository.schedules.map(schedule => ({
        name: schedule.name, status: schedule.status ?? null, cron: schedule.cron_schedule ?? null,
        jobName: schedule.pipeline_name ?? null, timezone: schedule.execution_timezone,
        lastTick: lastTickOrWindowNotice(schedule.recent_ticks, schedule.status, SCHEDULE_TICK_WINDOW_LABEL),
      })),
      sensors: repository.sensors.map(sensor => ({ name: sensor.name, status: sensor.status ?? null,
        lastTick: lastTickOrWindowNotice(sensor.recent_ticks, sensor.status, SENSOR_TICK_WINDOW_LABEL),
      })),
    })),
    runs: data.recent_runs.map(run => {
      const cap = Number(run.tags["dagster/max_runtime"]);
      return { runId: run.run_id, status: run.status, jobName: run.job_name ?? "작업 미확인",
        startTime: run.start_time ?? null, endTime: run.end_time ?? null, errorMessage: null,
        maxRuntimeSeconds: Number.isFinite(cap) && cap > 0 ? cap : null };
    }),
  };
}

export function CommonDagsterPanel() {
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ["pipeline", "dagster-runs", "summary"],
    queryFn: async ({ signal }) => {
      const response = await mapOps.read<Summary["data"]>(signal, "/pipeline/dagster-summary");
      // HTTP 200 degraded 응답도 실패로 취급해 마지막 정상 snapshot을 보존한다.
      if (response.data.status !== "ok") throw new Error("Dagster 상태를 확인하지 못했습니다. 마지막 정상 조회를 표시합니다.");
      // 손상된 응답도 저장 전에 거부해 마지막 정상 표를 유지한다.
      return { data: response.data, snapshot: toDagsterSnapshot(response.data) };
    },
    refetchInterval: query => isOpsAccessDenied(query.state.error) ? false : 30_000,
    staleTime: 0, gcTime: 0,
    retry: (count, error) => !isOpsAccessDenied(error) && count < 1,
  });
  if (isOpsAccessDenied(query.error)) {
    return <OpsListError message="Dagster 조회 권한을 확인하세요." />;
  }
  const data = query.data?.data;
  const base = data?.dagster_url.replace(/\/$/, "") ?? "";
  return <section className="map-common-surface min-w-0" aria-label="Dagster 운영 상태" data-testid="pipeline-dagster-runs-panel">
    <MapOpsLinks />
    <DagsterOperations snapshot={query.data?.snapshot ?? null}
      error={query.isError ? failureMessage("Dagster 연결을 확인하지 못했습니다. 마지막 정상 조회를 표시합니다.", query.error) : undefined}
      loading={query.isFetching} onRefresh={() => { void query.refetch(); }}
      runUrl={id => `${base}/runs/${encodeURIComponent(id)}`}
      scheduleUrl={(name, repository) => `${base}/locations/${encodeURIComponent(`${repository.name}@${repository.locationName}`)}/schedules/${encodeURIComponent(name)}`}
      locationUrl={data?.repositories[0] ? `${base}/locations/${encodeURIComponent(`${data.repositories[0].name}@${data.repositories[0].location_name}`)}` : undefined}
      showRunDetails selectedRunId={selectedRunId}
      onSelectRun={id => setSelectedRunId(current => current === id ? null : id)}
      renderRunDetail={run => run ? <div key={run.runId} className="min-w-0 space-y-2" data-testid="map-selected-run-detail">
        <h3 className="font-semibold">{run.jobName}</h3>
        <p className="break-all">실행 ID: <code>{run.runId}</code></p>
        <p>상태: {run.status} · 실행 시간 상한: {run.maxRuntimeSeconds ? `${run.maxRuntimeSeconds}초` : "미확인"}</p>
        <MapRunControls runId={run.runId} />
        <DagsterRunDetail runId={run.runId} refreshKey={query.dataUpdatedAt} />
      </div> : <p className="dagster-detail-body text-muted-foreground">실행을 고르면 여기에 상세가 보입니다.</p>}
      testId="map-common-dagster" />
  </section>;
}
