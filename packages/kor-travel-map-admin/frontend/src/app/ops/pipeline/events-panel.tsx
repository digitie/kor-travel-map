"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (list) · design-system: design.md · designed-as-app

import { isPipelineErrorEvent } from "@kor-travel/ui/collection-pipeline";
import { DagsterLogControls } from "@kor-travel/ui/dagster-workbench";
import { OpsListError, redactText, useOpsCursorList } from "@kor-travel/ui/ops";
import { type ColumnDef } from "@kor-travel/ui/virtual-table";
import { useMemo, useState } from "react";

import { mapOps } from "@/api/map-ops";
import {
  type ExecutionKind,
  type JobEventLevel,
  type PipelineDagsterRunDetailResponse,
  type PipelineJobEventRecord,
  usePipelineEvents,
} from "@/api/pipeline";
import { FilterBar, FilterField } from "@/components/filter-bar";
import { CursorPager } from "@/components/pagination-bar";
import { SectionCard } from "@/components/section-card";
import { LevelBadge } from "@/components/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  DataTable,
  DataTableClampCell,
  type DataTableColumnMeta,
} from "@/components/ui/data-table";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { NativeSelectOption } from "@/components/ui/native-select-option";
import { Skeleton } from "@/components/ui/skeleton";
import { NULL_GLYPH, formatDateTime, shortId } from "@/lib/format";
import { withOccurrenceKeys } from "@/lib/occurrence-key";
import { statusLabel } from "@/lib/status-label";

const LEVEL_OPTIONS: Array<JobEventLevel | "all"> = [
  "all",
  "critical",
  "error",
  "warning",
  "info",
  "debug",
];
const PAGE_SIZE = 50;

function positiveInteger(value: string): number | undefined {
  const parsed = Number(value.trim());
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : undefined;
}

export function PipelineEventsPanel({
  onSelectExecution,
  onUrlChange,
  providerDatasetId,
  syncScope,
  operationKey,
}: {
  onSelectExecution: (kind: ExecutionKind, id: string) => void;
  onUrlChange: (
    updates: Record<string, string | null>,
    mode?: "push" | "replace",
  ) => void;
  providerDatasetId: string;
  syncScope: string;
  /** membership identity의 나머지 한 축. 비우면 그 dataset/scope의 모든 operation. */
  operationKey: string;
}) {
  const [level, setLevel] = useState<JobEventLevel | "all">("all");
  const [jobId, setJobId] = useState("");
  const filterSignature = JSON.stringify([
    level,
    providerDatasetId,
    syncScope,
    operationKey,
    jobId,
  ]);
  const [paginationSignature, setPaginationSignature] =
    useState(filterSignature);
  const [cursorStack, setCursorStack] = useState<string[]>([]);

  // URL Back/Forward와 same-route pushState가 필터를 바꾸면 이전 filter의
  // opaque cursor를 같은 렌더에서 폐기한다. 서버 cursor fingerprint에 기대기
  // 전에 UI도 잘못된 재사용을 만들지 않는다.
  const paginationIsCurrent = paginationSignature === filterSignature;
  const activeCursorStack = paginationIsCurrent ? cursorStack : [];
  if (!paginationIsCurrent) {
    setPaginationSignature(filterSignature);
    setCursorStack([]);
  }

  const cursor = activeCursorStack.at(-1) ?? null;
  const providerDatasetIdFilter = positiveInteger(providerDatasetId);
  const syncScopeFilter = syncScope.trim() || undefined;
  const operationKeyFilter = operationKey.trim() || undefined;
  const events = usePipelineEvents({
    level: level === "all" ? undefined : level,
    provider_dataset_id: providerDatasetIdFilter,
    sync_scope: providerDatasetIdFilter ? syncScopeFilter : undefined,
    operation_key: providerDatasetIdFilter ? operationKeyFilter : undefined,
    job_id: jobId.trim() || undefined,
    page_size: PAGE_SIZE,
    cursor,
  });

  const items = events.data?.data.items ?? [];
  const nextCursor = events.data?.meta.page?.next_cursor ?? null;

  const resetPage = () => setCursorStack([]);

  const columns = useMemo<ColumnDef<PipelineJobEventRecord, unknown>[]>(
    () => [
      {
        id: "occurred_at",
        header: "발생",
        cell: ({ row }) => (
          <span className="whitespace-nowrap text-text-secondary">
            {formatDateTime(row.original.occurred_at)}
          </span>
        ),
      },
      {
        id: "level",
        header: "레벨",
        cell: ({ row }) => <LevelBadge level={row.original.level} />,
      },
      {
        id: "provider_dataset_id",
        header: "provider dataset ID",
        meta: { align: "right" } satisfies DataTableColumnMeta,
        cell: ({ row }) => (
          <span className="text-xs tabular-nums">
            {row.original.provider_dataset_id ?? NULL_GLYPH}
          </span>
        ),
      },
      {
        // provider/dataset 자연키 컬럼은 T-VN-33에서 ID로 접혔지만 sync_scope는
        // ID가 아니라 membership identity의 **다른 축**이다. 이 컬럼이 없으면
        // scope로 좁힌 이벤트 화면에서 각 행이 어느 scope 것인지 알 수 없다.
        id: "sync_scope",
        header: "scope",
        cell: ({ row }) => (
          <span className="font-mono text-xs">
            {row.original.sync_scope ?? NULL_GLYPH}
          </span>
        ),
      },
      {
        // scope와 같은 이유다 — 여러 operation의 이벤트가 뒤섞인 전역 스트림에서
        // 각 행이 어느 membership 것인지 판별할 열이 하나도 없었다.
        id: "operation_key",
        header: "operation",
        cell: ({ row }) => (
          <span className="font-mono text-xs">
            {row.original.operation_key ?? NULL_GLYPH}
          </span>
        ),
      },
      {
        id: "message",
        header: "메시지",
        meta: { wrap: true } satisfies DataTableColumnMeta,
        cell: ({ row }) => (
          <DataTableClampCell lines={2}>
            {row.original.message}
          </DataTableClampCell>
        ),
      },
      {
        id: "job",
        header: "작업",
        cell: ({ row }) => (
          <Button
            aria-label={`작업 ${shortId(row.original.job_id)} 상세 열기`}
            size="sm"
            type="button"
            variant="ghost"
            onClick={() => onSelectExecution("import_job", row.original.job_id)}
          >
            <span className="font-mono">{shortId(row.original.job_id)}</span>
          </Button>
        ),
      },
      {
        id: "code",
        header: "코드",
        cell: ({ row }) =>
          row.original.code ? (
            <span className="font-mono text-xs">{row.original.code}</span>
          ) : (
            <span className="text-text-tertiary">{NULL_GLYPH}</span>
          ),
      },
    ],
    [onSelectExecution],
  );

  return (
    <SectionCard
      description="어느 작업인지 모르는 상태에서 최근 error를 훑는 전역 스트림입니다."
      title="전역 job 이벤트"
    >
      <FilterBar>
        <FilterField label="레벨">
          <NativeSelect
            aria-label="이벤트 레벨 필터"
            value={level}
            onChange={(event) => {
              setLevel(event.target.value as JobEventLevel | "all");
              resetPage();
            }}
          >
            {LEVEL_OPTIONS.map((value) => (
              <NativeSelectOption key={value} value={value}>
                {value === "all" ? "전체" : statusLabel(value)}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </FilterField>
        <FilterField label="provider dataset ID">
          <Input
            aria-label="이벤트 provider dataset ID 필터"
            inputMode="numeric"
            min="1"
            type="number"
            value={providerDatasetId}
            onChange={(event) => {
              resetPage();
              onUrlChange(
                { provider_dataset_id: event.target.value.trim() || null },
                "replace",
              );
            }}
          />
        </FilterField>
        <FilterField label="sync scope">
          <Input
            aria-label="이벤트 sync scope 필터"
            disabled={!providerDatasetIdFilter}
            value={syncScope}
            onChange={(event) => {
              resetPage();
              onUrlChange(
                { sync_scope: event.target.value.trim() || null },
                "replace",
              );
            }}
          />
        </FilterField>
        <FilterField label="operation">
          {/* 이 값은 URL에서 읽어 **쿼리에 그대로 적용**되는데 보여 주거나 지울
                컨트롤이 없었다. 딥링크로 들어온 운영자는 목록이 특정 operation으로
                좁혀져 있다는 사실을 모른 채 빈 목록을 "이벤트 없음"으로 오독한다.
                적용되는 필터는 화면에 있어야 한다. */}
          <Input
            aria-label="이벤트 operation 필터"
            disabled={!providerDatasetIdFilter}
            placeholder="예: refresh_targeted"
            value={operationKey}
            onChange={(event) => {
              resetPage();
              onUrlChange(
                { operation_key: event.target.value.trim() || null },
                "replace",
              );
            }}
          />
        </FilterField>
        <FilterField label="작업 ID">
          <Input
            aria-label="이벤트 작업 ID 필터"
            placeholder="UUID"
            value={jobId}
            onChange={(event) => {
              setJobId(event.target.value);
              resetPage();
            }}
          />
        </FilterField>
      </FilterBar>

      <DataTable
        ariaLabel="전역 job 이벤트"
        columns={columns}
        data={items}
        emptyState={{
          title: "조건에 맞는 이벤트가 없습니다.",
          description: "레벨·dataset·작업 ID 필터를 넓혀 보세요.",
        }}
        error={events.error}
        errorTitle="이벤트 목록을 불러오지 못했습니다"
        getRowId={(row) => row.event_id}
        isError={events.isError}
        isLoading={events.isLoading}
        rowIdentity={(row) => JSON.stringify([row.occurred_at, row.event_id])}
        onRetry={() => events.refetch()}
      />

      <CursorPager
        ariaPrefix="job 이벤트"
        hasNext={Boolean(nextCursor)}
        isFetching={events.isFetching}
        isFirst={activeCursorStack.length === 0}
        summary={`page ${activeCursorStack.length + 1} · 이 페이지 ${items.length}건`}
        onFirst={resetPage}
        onNext={() =>
          nextCursor
            ? setCursorStack((stack) => [...stack, nextCursor])
            : undefined
        }
      />
    </SectionCard>
  );
}

type Detail = PipelineDagsterRunDetailResponse["data"];

// Map API의 after는 한 쪽의 실패 원인과 이벤트를 함께 가리킨다.
// 오류 필터는 서버 검색이 아니므로 같은 쪽을 유지하며 화면에서만 적용한다.
export function DagsterRunDetail({ runId, refreshKey }: { runId: string; refreshKey?: number }) {
  return <RunEventPage key={runId} runId={runId} refreshKey={refreshKey} />;
}

function RunEventPage({ runId, refreshKey }: { runId: string; refreshKey?: number }) {
  const [errorsOnly, setErrorsOnly] = useState(false);
  const page = useOpsCursorList(async ({ pageSize, cursor }, signal) => {
    const { data } = await mapOps.read<Detail>(
      signal, "/pipeline/dagster-runs/" + encodeURIComponent(runId), { page_size: pageSize, after: cursor },
    );
    if (data.status !== "ok" || (data.run && data.run.run_id !== runId) ||
        !Array.isArray(data.events) || data.events.length > pageSize ||
        (data.event_has_more && (!data.event_cursor?.trim() || data.event_cursor === cursor))) {
      throw new Error("실행 로그 응답을 확인하세요.");
    }
    const events = data.events.map(event => ({
      message: event.message ? redactText(event.message) : NULL_GLYPH,
      label: redactText(event.level ?? event.event_type),
      error: isPipelineErrorEvent(event) || /FAIL/i.test(event.dagster_event_type ?? event.event_type),
    }));
    const reason = data.failure_reason && redactText(data.failure_reason);
    return { items: [{ events, reason }], nextCursor: data.event_has_more ? data.event_cursor : null };
  }, runId, { filterKey: runId, pageSize: 50, refreshKey });
  const current = page.status === "error" ? undefined : page.items[0];
  const visible = current?.events.filter(event => !errorsOnly || event.error) ?? [];
  const next = page.nextCursor;

  return (
    <div
      aria-busy={page.status === "loading" || undefined}
      className="mt-2 space-y-2 border-l-2 border-border pl-3"
      data-testid={`pipeline-dagster-run-detail-${runId}`}
      id={`pipeline-dagster-run-detail-${runId}`}
    >
      {page.status === "loading" && !current && <Skeleton className="h-4 w-2/3" />}
      {page.status === "error" && <OpsListError message="Dagster run 상세 호출 실패" onRetry={page.reload} />}
      {current?.reason && (
        <Alert variant="destructive">
          <AlertTitle>실패 원인</AlertTitle>
          <AlertDescription className="break-all">{current.reason}</AlertDescription>
        </Alert>
      )}
      {current && (
        <div className="space-y-2 text-sm">
          <DagsterLogControls
            errorsOnly={errorsOnly}
            onFilter={setErrorsOnly}
            onFirstPage={page.cursor ? page.goFirst : undefined}
            onNextPage={next ? () => page.goNext(next) : undefined}
          />
          {errorsOnly && !visible.length && (
            <p className="text-text-secondary" role="status">
              {next
                ? `이 페이지(${page.pageSize}건)에 오류 로그가 없습니다. 다음 로그 페이지를 확인하세요.`
                : "이 페이지에 오류 로그가 없습니다."}
            </p>
          )}
          {visible.length > 0 && (
            <ul className="space-y-1">
              {withOccurrenceKeys(visible, event => JSON.stringify([runId, event])).map(({ key, value }) => (
                <li className="flex flex-wrap items-center gap-2" key={key}>
                  <span className="font-mono text-2xs text-text-secondary">{value.label}</span>
                  <span className="break-all">{value.message}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
