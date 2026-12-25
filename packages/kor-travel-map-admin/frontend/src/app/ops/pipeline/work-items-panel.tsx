"use client";

/**
 * 실행 타임라인 — 공용 `WorkItemList`·`WorkItemDetail`(parity §3.2, G7).
 *
 * 몸체는 `{ops}/work-items`(파이프라인 root = 갱신 요청·독립 적재 작업). 필터·cursor·선택은 이 화면이 URL로
 * 쥔다(`?execution=kind:id`·`?kind=`·`?status=`·`?provider_dataset_id=&sync_scope=&operation_key=`·
 * `?load_batch_id=`·`?parent_job_id=`). 행 동작(취소 `request.cancel`·즉시 실행 `request.dispatch`)과 생성
 * (`request.create`)은 모두 `POST {ops}/actions` 한 길이다 — 멱등 키·tier·감사·결과 미상 복구가 공용 규칙이다.
 */

import {
  ActionHistory,
  FilterBar,
  OPS_DEFAULT_PAGE_SIZE,
  OpsScreenAction,
  WorkItemDetail,
  WorkItemList,
  type FilterField,
  type OpsActionRunResponse,
  type OpsAllowedAction,
  type OpsEventMinLevel,
  type OpsWorkItemRelation,
  type WorkItemChip,
} from "@kor-travel/ui/ops";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useMemo, useState } from "react";

import { failureMessage } from "@/api/error-message";
import { mapAllowedActions } from "@/api/map-ops-actions";
import {
  datasetKey,
  type NewerBaseline,
  useActionHistory,
  useNewerWorkItems,
  useRequestCreateActions,
  useWorkItemDetail,
  useWorkItemEvents,
  useWorkItems,
  WORK_ITEM_KIND_LABELS,
  type WorkItemFilters,
} from "@/api/map-ops-parity";
import { useMapAccess, useMapControls } from "@/components/map-ops-controls";
import { mapRunHref } from "@/lib/admin-nav";

const FILTER_FIELDS: readonly FilterField[] = [
  {
    kind: "select", name: "kind", label: "종류", allLabel: "전체",
    options: [
      { value: "update_request", label: "갱신 요청" },
      { value: "import_job", label: "적재 작업" },
    ],
  },
  {
    kind: "select", name: "status", label: "상태", allLabel: "전체",
    options: [
      { value: "queued", label: "실행 대기" },
      { value: "running", label: "실행 중" },
      { value: "done", label: "완료" },
      { value: "failed", label: "실패" },
      { value: "cancelled", label: "취소됨" },
    ],
  },
  { kind: "text", name: "created_from", label: "생성 시작(ISO)", placeholder: "2026-12-01T00:00:00+09:00" },
  { kind: "text", name: "created_to", label: "생성 끝(ISO)", placeholder: "2026-12-31T23:59:59+09:00" },
];

const CREATE_TARGET = { kind: "work_item", id: "update_request" } as const;
// 큐 sensor를 RUNNING으로 확인하지 못한 모든 경우(로딩·조회 실패·중지·누락·Dagster 불가). 구체 원인은 상태 스트립의
// 경보가 보인다 — 버튼 사유는 공용 문구("지금 상태에서는 실행할 수 없습니다.")로 둔다(날 코드가 보이지 않게).
const QUEUE_NOT_CONFIRMED = "ACTION_BLOCKED";

function workItemHref(kind: string, itemId: string): string {
  return `/ops/pipeline?execution=${encodeURIComponent(`${kind}:${itemId}`)}`;
}

function relatedHref(relation: OpsWorkItemRelation): string | null {
  if (relation.kind === "import_job" || relation.kind === "update_request") {
    return workItemHref(relation.kind, relation.id);
  }
  if (relation.kind === "run") return mapRunHref(relation.id);
  if (relation.kind === "load_batch") {
    return `/ops/pipeline?load_batch_id=${encodeURIComponent(relation.id)}`;
  }
  return null;
}

const LINKS = {
  workItem: workItemHref,
  run: mapRunHref,
  dataset: (key: string) => `/ops/datasets?dataset=${encodeURIComponent(key)}`,
  related: relatedHref,
};

/** 생성 결과 `effect.work_item` → 그 작업. */
function createdWorkItem(response: OpsActionRunResponse): { kind: string; item_id: string } | null {
  const raw = response.effect?.work_item;
  if (!raw || typeof raw !== "object") return null;
  const { kind, item_id: itemId } = raw as { kind?: unknown; item_id?: unknown };
  return typeof kind === "string" && typeof itemId === "string" ? { kind, item_id: itemId } : null;
}

function PlanPreview({ response }: { response: OpsActionRunResponse }) {
  const plan = response.effect?.plan as
    | { dataset_memberships?: Array<{ provider_dataset_id: number; sync_scope: string; operation_key: string }>; matched_scope?: unknown }
    | undefined;
  if (!plan) return null;
  const members = plan.dataset_memberships ?? [];
  return (
    <div className="grid gap-1 text-xs" data-slot="request-dry-run-plan">
      <span className="font-semibold">영향 membership {members.length}건</span>
      <ul className="grid gap-0.5 font-mono">
        {members.slice(0, 50).map((m) => (
          <li key={datasetKey(m.provider_dataset_id, m.sync_scope, m.operation_key)}>
            #{m.provider_dataset_id} · {m.sync_scope} · {m.operation_key}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** 갱신 요청 생성 — 서버 명세(scope 6종·catalog 연쇄 선택·실행 방식·우선순위)대로 그린다. */
export function RequestCreateAction({
  queueOperational,
  onCreated,
}: {
  queueOperational: boolean;
  onCreated: (kind: string, itemId: string) => void;
}) {
  const access = useMapAccess();
  const query = useRequestCreateActions(Boolean(access));
  const queryClient = useQueryClient();
  const controls = useMapControls(access as NonNullable<typeof access>, () => {
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "executions"] });
  });
  if (!access) return null;
  const items = mapAllowedActions(access, "work_item", query.data?.data.items ?? []);
  const real = items.find((item) => !item.dry_run);
  const dry = items.find((item) => item.dry_run) ?? null;
  if (!real) return null;
  // 큐 sensor가 RUNNING으로 확인되기 전에는 새 요청을 만들지 않는다(대기열에 쌓여 영영 처리되지 않을 수 있다).
  const allowed: OpsAllowedAction = queueOperational
    ? real
    : { ...real, disabled_reason: real.disabled_reason ?? QUEUE_NOT_CONFIRMED };
  return (
    <OpsScreenAction
      allowed={allowed}
      previewAllowed={dry}
      target={CREATE_TARGET}
      handlers={controls.actions}
      label="갱신 요청 생성"
      description="같은 범위의 활성 요청이 있으면 새로 만들지 않고 그 요청을 돌려준다."
      onResult={(response) => {
        const created = createdWorkItem(response);
        if (created && (response.result === "accepted" || response.result === "unchanged")) {
          onCreated(created.kind, created.item_id);
        }
      }}
      renderOutcome={(response) => {
        const created = createdWorkItem(response);
        return (
          <>
            <PlanPreview response={response} />
            {created ? (
              <a className="text-xs underline" href={workItemHref(created.kind, created.item_id)}>
                타임라인에서 보기
              </a>
            ) : null}
          </>
        );
      }}
    />
  );
}

type Selected = { kind: string; id: string } | null;

export interface WorkItemsPanelProps {
  filters: WorkItemFilters;
  selected: Selected;
  onSelect: (kind: string, itemId: string) => void;
  onClose: () => void;
  onUrlChange: (updates: Record<string, string | null>, mode?: "push" | "replace") => void;
}

function useCursorStack(resetKey: string) {
  const [state, setState] = useState<{ key: string; stack: string[] }>({ key: resetKey, stack: [] });
  const stack = state.key === resetKey ? state.stack : [];
  return {
    cursor: stack.at(-1) ?? null,
    pageIndex: stack.length,
    first: () => setState({ key: resetKey, stack: [] }),
    next: (cursor: string) => setState({ key: resetKey, stack: [...stack, cursor] }),
  };
}

function SelectedDetail({ selected, onClose }: { selected: NonNullable<Selected>; onClose: () => void }) {
  const access = useMapAccess();
  const queryClient = useQueryClient();
  const detail = useWorkItemDetail(selected.kind, selected.id);
  const [minLevel, setMinLevel] = useState<OpsEventMinLevel | null>(null);
  const [eventPageSize, setEventPageSize] = useState(OPS_DEFAULT_PAGE_SIZE);
  const events = useCursorStack(`${selected.kind}:${selected.id}:${minLevel}:${eventPageSize}`);
  const eventQuery = useWorkItemEvents(selected.kind, selected.id, minLevel, eventPageSize, events.cursor);
  const [historyPageSize, setHistoryPageSize] = useState(20);
  const history = useCursorStack(`${selected.kind}:${selected.id}:${historyPageSize}`);
  const target = useMemo(() => ({ kind: selected.kind, id: selected.id }), [selected.kind, selected.id]);
  const historyQuery = useActionHistory(target, historyPageSize, history.cursor);
  // 공용 ActionHistory의 열 memo 의존성 — 렌더마다 새 함수면 열린 확인 대화가 목록 주기 조회에 닫힌다.
  const refetchHistory = historyQuery.refetch;
  const onHistoryResolved = useCallback(() => void refetchHistory(), [refetchHistory]);
  const controls = useMapControls(access as NonNullable<typeof access>, () => {
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "execution", selected.kind, selected.id] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "executions"] });
    void queryClient.invalidateQueries({ queryKey: ["ops-actions", "history"] });
  });
  if (!access) return null;
  const data = detail.data?.data ?? null;
  const filtered = data
    ? { ...data, item: { ...data.item, allowed_actions: mapAllowedActions(access, "work_item", data.item.allowed_actions ?? []) } }
    : null;
  return (
    <div className="grid gap-4" data-testid="pipeline-work-item-detail">
      <WorkItemDetail
        {...controls}
        data={filtered}
        meta={detail.data?.meta}
        links={LINKS}
        kindLabels={WORK_ITEM_KIND_LABELS}
        loading={detail.isLoading}
        error={detail.isError ? failureMessage("실행 상세를 불러오지 못했습니다.", detail.error) : null}
        onRetry={() => void detail.refetch()}
        onClose={onClose}
        events={{
          items: eventQuery.data?.data.items ?? data?.events ?? [],
          nextCursor: eventQuery.data?.meta.page?.next_cursor,
          hasPrev: events.pageIndex > 0,
          onFirst: events.first,
          onNext: events.next,
          minLevel,
          onMinLevelChange: setMinLevel,
          pageSize: eventPageSize,
          onPageSize: setEventPageSize,
          loading: eventQuery.isLoading,
          error: eventQuery.isError ? failureMessage("이벤트를 불러오지 못했습니다.", eventQuery.error) : null,
          onRetry: () => void eventQuery.refetch(),
        }}
      />
      <section aria-label="운영 동작 이력" className="grid gap-2">
        <h3 className="text-sm font-semibold">운영 동작 이력</h3>
        <ActionHistory
          items={historyQuery.data?.data.items ?? null}
          meta={historyQuery.data?.meta}
          loading={historyQuery.isLoading}
          error={historyQuery.isError ? failureMessage("동작 이력을 불러오지 못했습니다.", historyQuery.error) : null}
          onRetry={() => void historyQuery.refetch()}
          resolve={controls.actions.resolve}
          onResolved={onHistoryResolved}
          pager={{
            hasPrev: history.pageIndex > 0,
            nextCursor: historyQuery.data?.meta.page?.next_cursor,
            onFirst: history.first,
            onNext: history.next,
            pageSize: historyPageSize,
            onPageSize: setHistoryPageSize,
          }}
        />
      </section>
    </div>
  );
}

// 서버 `datetime.fromisoformat`이 받는 모양만 조회에 싣는다(입력 중인 미완성 값으로 422를 만들지 않는다).
const ISO_INSTANT = /^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?(Z|[+-]\d{2}:?\d{2})?)?$/;

function isoOrUndefined(value: string | undefined): string | undefined {
  const trimmed = value?.trim();
  return trimmed && ISO_INSTANT.test(trimmed) && !Number.isNaN(Date.parse(trimmed)) ? trimmed : undefined;
}

export function WorkItemsPanel({ filters: urlFilters, selected, onSelect, onClose, onUrlChange }: WorkItemsPanelProps) {
  const access = useMapAccess();
  const queryClient = useQueryClient();
  const filters = useMemo<WorkItemFilters>(
    () => ({
      ...urlFilters,
      created_from: isoOrUndefined(urlFilters.created_from),
      created_to: isoOrUndefined(urlFilters.created_to),
    }),
    [urlFilters],
  );
  const [pageSize, setPageSize] = useState(OPS_DEFAULT_PAGE_SIZE);
  const filterKey = JSON.stringify([filters, pageSize]);
  const pages = useCursorStack(filterKey);
  const list = useWorkItems(filters, pageSize, pages.cursor);
  // 새 작업 수의 기준은 **첫 쪽을 떠날 때의 첫 쪽 맨 위 행**이다(뒤 쪽 첫 행이 아니다 — 그보다 첫 쪽 전부가 새것이다).
  const [baseline, setBaseline] = useState<{ key: string; ref: NewerBaseline | null }>({ key: filterKey, ref: null });
  const baselineRef = baseline.key === filterKey && pages.cursor ? baseline.ref : null;
  const newer = useNewerWorkItems(filters, baselineRef);
  const nextPage = (cursor: string) => {
    if (pages.pageIndex === 0) {
      const top = list.data?.data.items[0];
      setBaseline({ key: filterKey, ref: top ? { kind: top.kind, item_id: top.item_id, created_at: top.created_at } : null });
    }
    pages.next(cursor);
  };
  const controls = useMapControls(access as NonNullable<typeof access>, () => {
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "executions"] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline", "execution"] });
  });
  const chips = useMemo<WorkItemChip[]>(() => {
    const out: WorkItemChip[] = [];
    if (filters.provider_dataset_id !== undefined) {
      out.push({
        key: "dataset",
        label: `데이터셋 #${filters.provider_dataset_id}${filters.sync_scope ? ` · ${filters.sync_scope}` : ""}${
          filters.operation_key ? ` · ${filters.operation_key}` : ""
        }`,
        onRemove: () => onUrlChange({ provider_dataset_id: null, sync_scope: null, operation_key: null }),
      });
    }
    if (filters.load_batch_id) {
      out.push({ key: "batch", label: `적재 묶음 ${filters.load_batch_id.slice(0, 8)}`, onRemove: () => onUrlChange({ load_batch_id: null }) });
    }
    if (filters.parent_job_id) {
      out.push({ key: "parent", label: `부모 작업 ${filters.parent_job_id.slice(0, 8)}`, onRemove: () => onUrlChange({ parent_job_id: null }) });
    }
    return out;
  }, [filters, onUrlChange]);
  // 공용 WorkItemList는 items가 바뀔 때마다 선택 행으로 스크롤한다 — 렌더마다 새 배열이면 주기 조회마다 끌려간다.
  const items = useMemo(
    () =>
      access && list.data
        ? list.data.data.items.map((item) => ({
            ...item,
            allowed_actions: mapAllowedActions(access, "work_item", item.allowed_actions ?? []),
          }))
        : null,
    [access, list.data],
  );
  if (!access) return null;
  return (
    <div
      className={selected ? "grid gap-6 xl:grid-cols-[minmax(0,1fr)_var(--rail)]" : "space-y-6"}
      data-testid="pipeline-work-items"
    >
      <div className="min-w-0">
        <WorkItemList
          {...controls}
          items={items}
          meta={list.data?.meta}
          selectedKey={selected ? `${selected.kind}:${selected.id}` : null}
          onSelect={(item) => onSelect(item.kind, item.item_id)}
          links={LINKS}
          kindLabels={WORK_ITEM_KIND_LABELS}
          chips={chips}
          filters={
            <FilterBar
              label="실행 필터"
              fields={FILTER_FIELDS}
              values={{
                kind: urlFilters.kind, status: urlFilters.status,
                created_from: urlFilters.created_from, created_to: urlFilters.created_to,
              }}
              onChange={(values) => {
                const next = {
                  kind: typeof values.kind === "string" && values.kind ? values.kind : null,
                  status: typeof values.status === "string" && values.status ? values.status : null,
                  created_from: typeof values.created_from === "string" && values.created_from ? values.created_from : null,
                  created_to: typeof values.created_to === "string" && values.created_to ? values.created_to : null,
                };
                // 선택 필드는 조사 단계라 history에 남기고(push), 시각 문자열은 글자마다 history를 쌓지 않게 바꿔 쓴다.
                const selectChanged = next.kind !== (filters.kind ?? null) || next.status !== (filters.status ?? null);
                onUrlChange(next, selectChanged ? "push" : "replace");
              }}
            />
          }
          pager={{
            hasPrev: pages.pageIndex > 0,
            nextCursor: list.data?.meta.page?.next_cursor,
            onFirst: pages.first,
            onNext: nextPage,
            pageIndex: pages.pageIndex,
            pageSize,
            onPageSize: setPageSize,
          }}
          newerCount={pages.cursor ? (newer.data ?? null) : null}
          onJumpToFirst={pages.first}
          loading={list.isLoading}
          error={list.isError ? failureMessage("실행 목록을 불러오지 못했습니다.", list.error) : null}
          onRetry={() => void list.refetch()}
        />
      </div>
      {selected ? (
        <div className="min-w-0">
          <SelectedDetail key={`${selected.kind}:${selected.id}`} selected={selected} onClose={onClose} />
        </div>
      ) : null}
    </div>
  );
}
