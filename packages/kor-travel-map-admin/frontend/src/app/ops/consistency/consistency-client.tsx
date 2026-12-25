"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (dashboard) · design-system: design.md · designed-as-app

import { type ColumnDef, type SortingState } from "@kor-travel/ui/virtual-table";
import { RefreshCwIcon } from "lucide-react";
import { useState } from "react";

import {
  type ConsistencyReportsListParams,
  type IntegrityIssueStatus,
  type IntegrityIssuesListParams,
  type OpsConsistencyReportRecord,
  type OpsIntegrityIssueRecord,
  useConsistencyReports,
  useIntegrityIssues,
  useOpsMetrics,
} from "@/api/ops";
import { AdminShell } from "@/components/admin-shell";
import { ShellActionLabel } from "@/components/shell-action-label";
import { EntityLink } from "@/components/entity-link";
import { FilterField } from "@/components/filter-bar";
import { SectionCard } from "@/components/section-card";
import { StatStrip } from "@/components/stat-strip";
import { LevelBadge } from "@/components/status-badge";
import {
  Alert,
  AlertActions,
  AlertDescription,
  AlertTitle,
} from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  DataTable,
  DataTableClampCell,
  type DataTableColumnMeta,
} from "@/components/ui/data-table";
import { NativeSelect } from "@/components/ui/native-select";
import { NativeSelectOption } from "@/components/ui/native-select-option";
import { NULL_GLYPH, formatCount, formatDateTime, shortId } from "@/lib/format";
import { statusLabel, toneFor } from "@/lib/status-label";

const issueStatuses: Array<IntegrityIssueStatus | "all"> = [
  "open",
  "acknowledged",
  "resolved",
  "ignored",
  "all",
];

/**
 * consistency 계열 severity(`OK` · `WARN` · `ERROR` · `critical` …)를 tone 테이블 키로 정규화한다
 * — `WARN`은 사전에 없어 raw로 렌더되던 값이라 `warning`으로 접는다(M28: enum raw 렌더 금지).
 */
function severityStatus(value: string | null | undefined): string | null {
  if (value == null) return null;
  const normalized = value.trim().toLowerCase();
  if (normalized === "warn") return "warning";
  return normalized;
}

const reportColumns: ColumnDef<OpsConsistencyReportRecord, unknown>[] = [
  {
    id: "report",
    header: "리포트",
    enableSorting: false,
    cell: ({ row }) => (
      <span className="font-mono text-xs slashed-zero">
        {shortId(row.original.report_id)}
      </span>
    ),
  },
  {
    id: "batch",
    header: "배치",
    enableSorting: false,
    cell: ({ row }) => (
      <EntityLink
        className="text-xs"
        id={row.original.batch_id}
        kind="loadBatch"
      >
        {shortId(row.original.batch_id)}
      </EntityLink>
    ),
  },
  {
    accessorKey: "severity_max",
    header: "심각도",
    cell: ({ row }) => (
      <LevelBadge level={severityStatus(row.original.severity_max)} />
    ),
  },
  {
    accessorKey: "finished_at",
    header: "완료",
    cell: ({ row }) => (
      <span className="text-text-secondary">
        {formatDateTime(row.original.finished_at)}
      </span>
    ),
  },
];

const issueColumns: ColumnDef<OpsIntegrityIssueRecord, unknown>[] = [
  {
    id: "issue",
    header: "이슈",
    enableSorting: false,
    cell: ({ row }) => (
      <span className="font-mono text-xs slashed-zero">
        {shortId(row.original.issue_id)}
      </span>
    ),
  },
  {
    accessorKey: "severity",
    header: "심각도",
    cell: ({ row }) => (
      <LevelBadge level={severityStatus(row.original.severity)} />
    ),
  },
  {
    id: "provider_dataset",
    header: "제공자 데이터셋",
    cell: ({ row }) =>
      row.original.provider_dataset_id ? (
        <EntityLink
          id=""
          kind="issue"
          params={{
            provider_dataset_id: String(row.original.provider_dataset_id),
          }}
        >
          {row.original.provider
            ? `${row.original.provider} · #${row.original.provider_dataset_id}`
            : `#${row.original.provider_dataset_id}`}
        </EntityLink>
      ) : (
        <span className="text-text-tertiary">{NULL_GLYPH}</span>
      ),
  },
  {
    accessorKey: "message",
    header: "메시지",
    enableSorting: false,
    meta: { wrap: true } satisfies DataTableColumnMeta,
    cell: ({ row }) => (
      <DataTableClampCell lines={2}>{row.original.message}</DataTableClampCell>
    ),
  },
  {
    accessorKey: "detected_at",
    header: "감지",
    cell: ({ row }) => (
      <span className="text-text-secondary">
        {formatDateTime(row.original.detected_at)}
      </span>
    ),
  },
];

/**
 * 요약 stat의 e2e 훅(값 단언이 소유 stat으로 scope되도록 stat마다 하나씩).
 * e2e/consistency-drilldown.spec.ts · e2e/live/ops-consistency-drilldown-roundtrip.live.spec.ts가
 * 이 testid로 stat을 잡는다. SectionCard는 `[data-slot="card"]` + 제목 텍스트로 scope한다.
 */
const STAT_TEST_ID = {
  checkedAt: "stat-checked-at",
  latestSeverity: "stat-latest-severity",
  openIssues: "stat-open-issues",
} as const;

/** 표의 정렬을 서버의 `sort`/`order`로 바꾼다. 정렬할 수 있는 열의 id는 서버의 칸 이름과 같다. */
function sortParams<Sort>(sorting: SortingState): {
  sort?: Sort;
  order?: "asc" | "desc";
} {
  const first = sorting[0];
  if (!first) return {};
  return { sort: first.id as Sort, order: first.desc ? "desc" : "asc" };
}

export function ConsistencyClient() {
  const [reportSorting, setReportSorting] = useState<SortingState>([]);
  const [issueSorting, setIssueSorting] = useState<SortingState>([]);
  const [status, setStatus] = useState<IntegrityIssueStatus | "all">("open");
  const metrics = useOpsMetrics();
  const metricsData = metrics.data?.data;
  const reports = useConsistencyReports({
    page_size: 20,
    ...sortParams<ConsistencyReportsListParams["sort"]>(reportSorting),
  });
  const issues = useIntegrityIssues({
    status: status === "all" ? undefined : status,
    page_size: 100,
    ...sortParams<IntegrityIssuesListParams["sort"]>(issueSorting),
  });

  const refreshAll = () => {
    void metrics.refetch();
    void reports.refetch();
    void issues.refetch();
  };
  const isRefreshing =
    metrics.isFetching || reports.isFetching || issues.isFetching;

  const reportItems = reports.data?.data.items ?? [];
  const issueItems = issues.data?.data.items ?? [];

  const latestSeverity = severityStatus(
    metricsData?.latest_consistency_report?.severity_max ?? "none",
  );
  const queryError =
    metrics.error?.message ?? reports.error?.message ?? issues.error?.message;

  return (
    <AdminShell
      actions={
        <Button
          loading={isRefreshing}
          type="button"
          variant="outline"
          onClick={refreshAll}
        >
          <RefreshCwIcon data-icon="inline-start" />
          <ShellActionLabel>새로고침</ShellActionLabel>
        </Button>
      }
      description="정합성 리포트와 이슈 큐를 조회합니다."
      title="정합성 점검"
    >
      <div className="flex flex-col gap-6">
        {metrics.isError || reports.isError || issues.isError ? (
          <Alert variant="destructive">
            <AlertTitle>consistency 조회 실패</AlertTitle>
            <AlertDescription>
              {queryError ?? "서버가 응답하지 않았거나 요청이 거부되었습니다."}
            </AlertDescription>
            <AlertActions>
              <Button
                loading={isRefreshing}
                size="sm"
                type="button"
                variant="outline"
                onClick={refreshAll}
              >
                다시 시도
              </Button>
            </AlertActions>
          </Alert>
        ) : null}

        <StatStrip
          ariaLabel="정합성 요약"
          isLoading={metrics.isLoading}
          items={[
            {
              key: "open-issues",
              label: "열린 이슈",
              value: metricsData?.data_integrity_issues.open_total,
              unit: "건",
              caption: "열린 정합성 이슈",
              testId: STAT_TEST_ID.openIssues,
            },
            {
              key: "latest-severity",
              label: "최근 심각도",
              value: statusLabel(latestSeverity),
              tone: toneFor(latestSeverity),
              caption: "최근 consistency 리포트 기준",
              testId: STAT_TEST_ID.latestSeverity,
            },
            {
              key: "checked-at",
              label: "점검 시각",
              value: (
                <span className="text-sm font-medium">
                  {formatDateTime(metricsData?.checked_at)}
                </span>
              ),
              caption: "마지막 점검 시각",
              testId: STAT_TEST_ID.checkedAt,
            },
          ]}
        />

        <section className="grid gap-6 xl:grid-cols-2">
          <SectionCard
            actions={
              <span className="text-xs text-text-secondary tabular-nums">
                <span>
                  {formatCount(reports.data ? reportItems.length : null, {
                    loading: reports.isLoading,
                  })}
                </span>{" "}
                건
              </span>
            }
            description="정렬한 차례로 20건까지 보입니다. 처음은 최신 순입니다."
            title="점검 보고서"
          >
            <DataTable
              columns={reportColumns}
              data={reportItems}
              getRowId={(row) => row.report_id}
              isLoading={reports.isLoading}
              emptyState={{
                title: "데이터가 없습니다.",
                description:
                  "consistency batch가 끝나면 리포트가 여기에 쌓입니다.",
              }}
              onSortingChange={setReportSorting}
              sorting={reportSorting}
              skeletonRowCount={5}
            />
          </SectionCard>

          <SectionCard
            actions={
              <FilterField label="상태">
                <NativeSelect
                  aria-label="issue status"
                  size="sm"
                  value={status}
                  onChange={(event) =>
                    setStatus(
                      event.target.value as IntegrityIssueStatus | "all",
                    )
                  }
                >
                  {issueStatuses.map((item) => (
                    <NativeSelectOption key={item} value={item}>
                      {item === "all" ? "전체" : statusLabel(item)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </FilterField>
            }
            description="상태별 후속 처리 대상. 정렬한 차례로 100건까지 보입니다."
            title="정합성 이슈"
          >
            <DataTable
              columns={issueColumns}
              data={issueItems}
              getRowId={(row) => row.issue_id}
              isLoading={issues.isLoading}
              emptyState={{
                title: "데이터가 없습니다.",
                description:
                  status === "all"
                    ? "기록된 정합성 이슈가 없습니다."
                    : "상태 필터를 전체로 바꾸면 다른 상태의 이슈를 볼 수 있습니다.",
              }}
              onSortingChange={setIssueSorting}
              sorting={issueSorting}
              skeletonRowCount={5}
            />
          </SectionCard>
        </section>
      </div>
    </AdminShell>
  );
}
