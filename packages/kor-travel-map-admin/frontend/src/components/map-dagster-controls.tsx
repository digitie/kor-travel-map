"use client";

import {
  OPS_COLLECTIONS_LABEL, RunDetail, ScheduleBoard, useOpsQuery, type OpsRunDetail, type OpsScheduleItem, type OpsScheduleList,
} from "@kor-travel/ui/ops";
import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useMemo } from "react";

import { failureMessage } from "@/api/error-message";
import { mapOps } from "@/api/map-ops";
import { mapAllowedActions, type MapAccess } from "@/api/map-ops-actions";
import { MAP_COLLECTIONS_HREF, MAP_OPS_ROUTES, mapFailureHref, mapRunHref } from "@/lib/admin-nav";
import { SCHEDULE_TICK_WINDOW_LABEL, SENSOR_TICK_WINDOW_LABEL } from "@/lib/dagster-tick-window";

import { useMapAccess, useMapControls } from "./map-ops-controls";

// 공용 표의 열 memo 의존성이라 모듈 상수로 둔다(`useMapControls` 주석).
const SCHEDULE_LINKS = {
  run: mapRunHref,
  // 센서도 스케줄 탭의 `?schedule=sensor:<이름>` 딥링크로 연다(그 대상 이력이 함께 보인다).
  schedule: (item: OpsScheduleItem) =>
    MAP_OPS_ROUTES.schedules + "&schedule=" + encodeURIComponent(item.kind === "schedule" ? item.name : `sensor:${item.name}`),
};

function useDagsterControls(access: MapAccess, refresh: () => void) {
  const cache = useQueryClient();
  return useMapControls(access, () => {
    refresh();
    for (const key of ["schedules", "overview", "dagster-runs"]) {
      void cache.invalidateQueries({ queryKey: ["pipeline", key] });
    }
  });
}

function Run({ runId, access }: { runId: string; access: MapAccess }) {
  const detail = useOpsQuery(["run", runId], async signal => {
    const { data, meta } = await mapOps.read<OpsRunDetail>(signal, "/dagster/runs/" + encodeURIComponent(runId));
    if (data.run.run_id !== runId) throw new Error("실행 ID가 일치하지 않습니다.");
    return { data: { ...data, allowed_actions: mapAllowedActions(access, "run", data.allowed_actions) }, meta };
  });
  const controls = useDagsterControls(access, detail.refresh);
  const failures = access.capabilities.has("failures");
  const links = useMemo(() => ({ run: mapRunHref, signature: failures ? mapFailureHref : undefined }), [failures]);
  return (
    <RunDetail
      {...controls} data={detail.data?.data ?? null} meta={detail.data?.meta}
      links={links}
      loading={detail.loading} error={detail.failed ? failureMessage("실행 상세를 불러오지 못했습니다.", detail.error) : undefined}
      onRetry={detail.retry}
    />
  );
}

export function MapRunControls({ runId }: { runId: string }) {
  const access = useMapAccess();
  if (!access?.capabilities.has("dagster") || !/^[a-zA-Z0-9_-]{1,128}$/.test(runId)) return null;
  return <Run key={runId} runId={runId} access={access} />;
}

type BoardSelection = {
  /** 강조할 행(`scheduleItemKey` = `<kind>:<name>`, deep link `?schedule=`). */
  selectedKey?: string | null;
  onSelect?: (item: OpsScheduleItem) => void;
};

function Board({ access, selectedKey, onSelect }: { access: MapAccess } & BoardSelection) {
  const board = useOpsQuery("schedules", async signal => {
    const { data, meta } = await mapOps.read<OpsScheduleList>(signal, "/dagster/schedules");
    // Map 명령의 대상은 종류와 이름뿐이다. 저장소만 다른 동명 대상에는 명령을 보내지 않는다.
    const keys = data.items.map(item => JSON.stringify([item.kind, item.name]));
    const seen = new Set<string>();
    const repeated = new Set<string>();
    for (const key of keys) {
      if (seen.has(key)) repeated.add(key);
      seen.add(key);
    }
    const items = data.items.map((item, index) => ({
      ...item,
      allowed_actions: repeated.has(keys[index]) ? [] : mapAllowedActions(access, item.kind, item.allowed_actions),
    }));
    return { items, meta };
  });
  const controls = useDagsterControls(access, board.refresh);
  return (
    <section aria-label="스케줄·센서 조회" className="space-y-2">
      <p className="text-sm text-muted-foreground">
        마지막 tick이 비어 있을 때(—) · 스케줄 {SCHEDULE_TICK_WINDOW_LABEL} · 센서 {SENSOR_TICK_WINDOW_LABEL}
        {" · "}주기는 <Link className="underline" href={MAP_COLLECTIONS_HREF}>{OPS_COLLECTIONS_LABEL}</Link>에서 바꿉니다.
      </p>
      <ScheduleBoard
        {...controls} items={board.data?.items ?? null} meta={board.data?.meta}
        links={SCHEDULE_LINKS}
        loading={board.loading} error={board.failed ? failureMessage("스케줄·센서를 불러오지 못했습니다.", board.error) : undefined}
        onRetry={board.retry}
        selectedKey={selectedKey} onSelect={onSelect}
      />
    </section>
  );
}

export function MapScheduleBoard(selection: BoardSelection = {}) {
  const access = useMapAccess();
  return access?.capabilities.has("dagster") ? <Board access={access} {...selection} /> : null;
}
