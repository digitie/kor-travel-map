"use client";

/**
 * `/ops/datasets` — 공용 `DatasetFreshness`·`DatasetDetail`·`PolicyEditor`(parity §2.4·§3.3, G8).
 *
 * 행은 provider×dataset×sync_scope×operation(`dimensions`)이고 key는 서버 `dataset_key`
 * (`"<provider_dataset_id>|<operation_key 또는 *>|<sync_scope>"`). 지금 갱신(`dataset.refresh`, 미리보기 포함)·
 * 정책 저장(`dataset.policy_update`, revision 낙관적 동시성)·fixture 미리보기(`x.map.dataset_preview`, dry-run
 * 전용)는 모두 `POST {ops}/actions`다. 비활성 이유는 서버가 정하고 실행 때 다시 본다.
 *
 * deep link: `?dataset=<dataset_key>&panel=history|policy|preview`. 옛 링크(`?provider_dataset_id=&sync_scope=&
 * operation_key=`)도 같은 행으로 연다.
 */

import {
  DatasetDetail,
  DatasetFreshness,
  JsonViewer,
  OpsScreenAction,
  type OpsActionRunResponse,
  type OpsDatasetDetail,
  type OpsDatasetItem,
  type OpsWorkItemRef,
} from "@kor-travel/ui/ops";
import { useQueryClient } from "@tanstack/react-query";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo } from "react";

import { failureMessage } from "@/api/error-message";
import { useOpsLiveInvalidation } from "@/api/live";
import { mapAllowedActions, type MapAccess } from "@/api/map-ops-actions";
import {
  datasetKey,
  parseDatasetKey,
  useFreshnessDataset,
  useFreshnessDatasets,
} from "@/api/map-ops-parity";
import { OPS_DATASET_LIVE_TOPICS, opsDatasetLiveBadgeLabel } from "@/api/datasets";
import { AdminShell } from "@/components/admin-shell";
import { useMapAccess, useMapControls } from "@/components/map-ops-controls";
import { ShellActionLabel } from "@/components/shell-action-label";
import { LiveBadge } from "@/components/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { RefreshCwIcon } from "lucide-react";
import { mapRunHref } from "@/lib/admin-nav";

const PREVIEW_PANEL = "preview";

function workItemHref(ref: OpsWorkItemRef): string {
  return `/ops/pipeline?execution=${encodeURIComponent(`${ref.kind}:${ref.item_id}`)}`;
}

function issuesHref(key: string): string {
  const id = key.split("|", 1)[0];
  return `/admin/issues?provider_dataset_id=${encodeURIComponent(id ?? "")}`;
}

/** 옛 deep link(`provider_dataset_id`·`sync_scope`·`operation_key`) → `dataset_key`. */
/**
 * 옛 deep link(`provider_dataset_id`·`sync_scope`·`operation_key`) → `dataset_key`. operation이 없으면 목록에서 같은
 * (dataset, 범위)인 행이 **하나뿐일 때만** 그 행으로 연다(옛 화면과 같다 — 여럿이면 고르지 않는다).
 */
function legacyDatasetKey(params: URLSearchParams, items: readonly OpsDatasetItem[] | undefined): string | null {
  const id = Number(params.get("provider_dataset_id") ?? "");
  const scope = params.get("sync_scope")?.trim();
  if (!Number.isSafeInteger(id) || id < 1 || !scope) return null;
  const operation = params.get("operation_key")?.trim() || null;
  const fallback = datasetKey(id, scope, operation);
  if (operation || !items) return fallback;
  const matches = items.filter((item) => {
    const parsed = parseDatasetKey(item.dataset_key);
    return parsed?.providerDatasetId === id && parsed.syncScope === scope;
  });
  return matches.length === 1 ? (matches[0]?.dataset_key ?? fallback) : fallback;
}

/** 미리보기·생성 결과 표시(`effect.plan`·`effect.preview`·`effect.work_item`). */
function DryRunEffect({ effect }: { effect: Record<string, unknown> }) {
  const work = effect.work_item as { kind?: string; item_id?: string } | undefined;
  return (
    <div className="grid gap-2 text-xs" data-slot="dataset-action-effect">
      {work?.kind && work.item_id ? (
        <a className="underline" href={workItemHref({ kind: work.kind, item_id: work.item_id, status: "queued" })}>
          실행 보기
        </a>
      ) : null}
      {effect.plan || effect.preview ? <JsonViewer value={effect.plan ?? effect.preview} /> : null}
    </div>
  );
}

// 공용 표의 열 memo 의존성이라 모듈 상수로 둔다(`useMapControls` 주석 — 새 객체면 동작 칸이 다시 mount된다).
const DETAIL_LINKS = { workItem: workItemHref, run: mapRunHref, issues: issuesHref };
const LIST_LINKS = {
  dataset: (key: string) => `/ops/datasets?dataset=${encodeURIComponent(key)}`,
  workItem: workItemHref,
  issues: (item: OpsDatasetItem) => issuesHref(item.dataset_key),
};
const renderDryRunPlan = (_item: OpsDatasetItem, effect: Record<string, unknown>) => <DryRunEffect effect={effect} />;

function rowActions(access: MapAccess, item: OpsDatasetItem): OpsDatasetItem {
  return {
    ...item,
    // 목록 행에는 지금 갱신(+미리보기)만 — 정책 편집·fixture 미리보기는 상세에서 한다(입력 명세가 있다).
    allowed_actions: mapAllowedActions(access, "dataset", item.allowed_actions).filter(
      (allowed) => allowed.action === "dataset.refresh",
    ),
  };
}

function PreviewPanel({
  detail,
  actions,
}: {
  detail: OpsDatasetDetail;
  actions: ReturnType<typeof useMapControls>["actions"];
}) {
  const access = useMapAccess();
  if (!access) return null;
  const [allowed] = mapAllowedActions(access, "dataset", detail.item.allowed_actions).filter(
    (item) => item.action === "x.map.dataset_preview",
  );
  if (!allowed) return <p className="text-sm text-muted-foreground">미리보기 권한이 없습니다.</p>;
  return (
    <div className="grid gap-3" data-testid="dataset-preview-panel">
      <p className="text-sm text-muted-foreground">
        fixture 원천으로 ETL 변환만 돌려 본다. 외부 provider 호출은 없다(예산 0).
      </p>
      <OpsScreenAction
        allowed={allowed}
        target={{ kind: "dataset", id: detail.item.dataset_key }}
        handlers={actions}
        dryRun
        label="fixture 미리보기"
        renderOutcome={(response: OpsActionRunResponse) =>
          response.effect ? <DryRunEffect effect={response.effect} /> : null
        }
      />
    </div>
  );
}

function Detail({
  access,
  selectedKey,
  panel,
  onPanelChange,
  onClose,
}: {
  access: MapAccess;
  selectedKey: string;
  panel: string | undefined;
  onPanelChange: (panel: string) => void;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const detail = useFreshnessDataset(selectedKey);
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["ops-dataset"] });
    void queryClient.invalidateQueries({ queryKey: ["ops-datasets"] });
  };
  const controls = useMapControls(access, refresh);
  const data = detail.data?.data ?? null;
  const filtered = useMemo<OpsDatasetDetail | null>(
    () =>
      data
        ? {
            ...data,
            item: {
              ...data.item,
              allowed_actions: mapAllowedActions(access, "dataset", data.item.allowed_actions).filter(
                (item) => item.action !== "x.map.dataset_preview",
              ),
            },
          }
        : null,
    [access, data],
  );
  return (
    <DatasetDetail
      {...controls}
      data={filtered}
      meta={detail.data?.meta}
      panel={panel}
      onPanelChange={onPanelChange}
      links={DETAIL_LINKS}
      extraPanels={
        data
          ? [{ key: PREVIEW_PANEL, label: "fixture 미리보기", render: () => <PreviewPanel detail={data} actions={controls.actions} /> }]
          : []
      }
      onClose={onClose}
      onPolicySaved={refresh}
      loading={detail.isLoading}
      error={detail.isError ? failureMessage("데이터셋 상세를 불러오지 못했습니다.", detail.error) : null}
      onRetry={() => void detail.refetch()}
    />
  );
}

/**
 * 딥링크 판정. 목록이 도착했는데 링크한 행이 없으면 경고하고 상세·조작을 열지 않는다(fail-closed). 옛 tuple 링크가
 * 있는데 key를 만들 수 없으면(provider_dataset_id 형식 오류 등) 조용히 버리지 않고 같은 경고를 낸다. 상세(쓰기 동작
 * 포함)는 목록이 그 key를 담고 있다고 **확인한 뒤에만** 연다 — 목록 로딩 중·조회 실패에도 열지 않는다.
 */
function datasetLinkState(
  params: URLSearchParams,
  selectedKey: string | null,
  items: readonly OpsDatasetItem[] | undefined,
): { invalidLink: boolean; linkConfirmed: boolean } {
  const brokenLegacyLink = !params.get("dataset") && params.has("provider_dataset_id") && selectedKey === null;
  const listed = Boolean(selectedKey && items?.some((item) => item.dataset_key === selectedKey));
  return {
    invalidLink: brokenLegacyLink || Boolean(selectedKey && items && !listed),
    linkConfirmed: listed,
  };
}

export function FreshnessClient() {
  const access = useMapAccess();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const queryClient = useQueryClient();
  const live = useOpsLiveInvalidation({ topics: OPS_DATASET_LIVE_TOPICS });
  const list = useFreshnessDatasets();
  const selectedKey = searchParams.get("dataset") ?? legacyDatasetKey(searchParams, list.data?.data.items);
  const panel = searchParams.get("panel") ?? undefined;
  const controls = useMapControls(access as MapAccess, () => {
    void queryClient.invalidateQueries({ queryKey: ["ops-dataset"] });
  });

  const updateUrl = useCallback(
    (updates: Record<string, string | null>) => {
      const next = new URLSearchParams(searchParams.toString());
      for (const key of ["provider_dataset_id", "sync_scope", "operation_key"]) next.delete(key);
      for (const [key, value] of Object.entries(updates)) {
        if (value === null) next.delete(key);
        else next.set(key, value);
      }
      const query = next.toString();
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [pathname, router, searchParams],
  );

  const { invalidLink, linkConfirmed } = datasetLinkState(searchParams, selectedKey, list.data?.data.items);
  const items = useMemo(
    () => (access && list.data ? list.data.data.items.map((item) => rowActions(access, item)) : null),
    [access, list.data],
  );

  return (
    <AdminShell
      actions={
        <Button
          loading={list.isFetching}
          type="button"
          variant="outline"
          onClick={() => {
            void queryClient.invalidateQueries({ queryKey: ["ops-dataset"] });
          }}
        >
          <RefreshCwIcon data-icon="inline-start" />
          <ShellActionLabel>새로고침</ShellActionLabel>
        </Button>
      }
      meta={
        <LiveBadge
          data-testid="datasets-live-mode"
          label={opsDatasetLiveBadgeLabel(live)}
          state={live.state}
          title={live.lastError ?? `ops live: ${live.state}`}
        />
      }
      description="provider×dataset×범위×operation 신선도·갱신 정책·fixture 미리보기를 한 화면에서 본다."
      title="데이터셋 신선도"
    >
      {invalidLink ? (
        <Alert data-testid="invalid-dataset-deep-link" variant="destructive">
          <AlertTitle>유효하지 않은 데이터셋 링크</AlertTitle>
          <AlertDescription>
            URL의 데이터셋 key와 일치하는 행이 없어 상세와 조작을 열지 않았습니다. 목록에서 올바른 행을 선택하세요.
          </AlertDescription>
        </Alert>
      ) : null}
      {access ? (
        <div
          className={selectedKey ? "grid gap-6 xl:grid-cols-[minmax(0,1fr)_var(--rail)]" : "space-y-6"}
          data-testid="ops-datasets-freshness"
        >
          <div className="min-w-0">
            <DatasetFreshness
              {...controls}
              items={items}
              meta={list.data?.meta}
              filters
              listSources={["map_db", "dagster"]}
              selectedKey={selectedKey}
              onSelect={(item) => updateUrl({ dataset: item.dataset_key, panel: null })}
              links={LIST_LINKS}
              renderDryRunPlan={renderDryRunPlan}
              loading={list.isLoading}
              error={list.isError ? failureMessage("데이터셋 목록을 불러오지 못했습니다.", list.error) : null}
              onRetry={() => void list.refetch()}
            />
          </div>
          {selectedKey && linkConfirmed ? (
            <div className="min-w-0">
              <Detail
                key={selectedKey}
                access={access}
                selectedKey={selectedKey}
                panel={panel}
                onPanelChange={(value) => updateUrl({ panel: value })}
                onClose={() => updateUrl({ dataset: null, panel: null })}
              />
            </div>
          ) : null}
        </div>
      ) : null}
    </AdminShell>
  );
}
