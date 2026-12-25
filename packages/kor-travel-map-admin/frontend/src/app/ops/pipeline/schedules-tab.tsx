"use client";

/**
 * 스케줄 탭 — 공용 `ScheduleBoard`(parity §2.1) + 고른 대상의 운영 동작 이력(`ActionHistory`, G2).
 *
 * 시작·중지와 즉시 실행(`job.launch`)은 서버가 행에 내려 준 동작이다. 주기는 `/ops/collections`에서 바꾼다.
 * 결과 미상(`unknown`) 동작은 이력에서 운영자가 확정한다
 * (`POST {ops}/actions/{id}/resolve`) — 옛 schedule claim 해소를 대신한다. deep link `?schedule=<이름>`(센서는
 * `?schedule=sensor:<이름>`)이 고른 행이다.
 */

import { ActionHistory, type OpsScheduleItem } from "@kor-travel/ui/ops";
import { useCallback, useState } from "react";

import { failureMessage } from "@/api/error-message";
import { useActionHistory } from "@/api/map-ops-parity";
import { MapScheduleBoard } from "@/components/map-dagster-controls";
import { useMapAccess, useMapControls } from "@/components/map-ops-controls";

/** URL 값 → `scheduleItemKey`. */
function scheduleKeyFromParam(value: string | null): string | null {
  if (!value) return null;
  return value.startsWith("sensor:") || value.startsWith("schedule:") ? value : `schedule:${value}`;
}

/** 행 → URL 값(스케줄은 이름 그대로 — 옛 deep link와 같다). */
function scheduleParamFromItem(item: Pick<OpsScheduleItem, "kind" | "name">): string {
  return item.kind === "schedule" ? item.name : `sensor:${item.name}`;
}

function History({ target }: { target: { kind: string; id: string } }) {
  const access = useMapAccess();
  const [pageSize, setPageSize] = useState(20);
  const [stack, setStack] = useState<string[]>([]);
  const query = useActionHistory(target, pageSize, stack.at(-1) ?? null);
  const controls = useMapControls(access as NonNullable<typeof access>, () => void query.refetch());
  // 공용 ActionHistory 열 memo 의존성 — 새 함수면 열린 운영자 확정 대화가 부모 재렌더에 닫힌다.
  const refetch = query.refetch;
  const onResolved = useCallback(() => void refetch(), [refetch]);
  return (
    <section aria-label="운영 동작 이력" className="grid grid-cols-[minmax(0,1fr)] gap-2" data-testid="schedule-action-history">
      <h3 className="text-sm font-semibold">
        운영 동작 이력 · <span className="font-mono break-all">{target.id}</span>
      </h3>
      <ActionHistory
        items={query.data?.data.items ?? null}
        meta={query.data?.meta}
        loading={query.isLoading}
        error={query.isError ? failureMessage("동작 이력을 불러오지 못했습니다.", query.error) : null}
        onRetry={() => void query.refetch()}
        resolve={controls.actions.resolve}
        onResolved={onResolved}
        pager={{
          hasPrev: stack.length > 0,
          nextCursor: query.data?.meta.page?.next_cursor,
          onFirst: () => setStack([]),
          onNext: (cursor) => setStack([...stack, cursor]),
          pageSize,
          onPageSize: (size) => {
            setPageSize(size);
            setStack([]);
          },
        }}
      />
    </section>
  );
}

export function SchedulesTab({
  scheduleParam,
  onSelect,
}: {
  scheduleParam: string | null;
  onSelect: (value: string) => void;
}) {
  const selectedKey = scheduleKeyFromParam(scheduleParam);
  const separator = selectedKey?.indexOf(":") ?? -1;
  const target = selectedKey && separator > 0
    ? { kind: selectedKey.slice(0, separator), id: selectedKey.slice(separator + 1) }
    : null;
  return (
    <div className="space-y-6">
      <MapScheduleBoard selectedKey={selectedKey} onSelect={(item) => onSelect(scheduleParamFromItem(item))} />
      {target ? <History key={`${target.kind}:${target.id}`} target={target} /> : null}
    </div>
  );
}
