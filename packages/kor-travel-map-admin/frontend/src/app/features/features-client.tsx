"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (map) · design-system: design.md · designed-as-app

import type { LngLatBounds, Map as MapLibreMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import {
  ExternalLinkIcon,
  GitCompareArrowsIcon,
  BellIcon,
  CalendarDaysIcon,
  FuelIcon,
  MountainIcon,
  RouteIcon,
  MapPinnedIcon,
  XIcon,
  SlidersHorizontalIcon,
} from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type ColumnDef,
  type SortingState,
} from "@kor-travel/ui/virtual-table";

import { opsDatasetCatalogOptions, useOpsDatasetCatalog } from "@/api/datasets";
import {
  FEATURE_CLUSTER_MAX_ZOOM,
  FEATURE_KINDS,
  FEATURE_LIFECYCLE_STATES,
  FEATURE_PUBLICATION_STATES,
  FEATURE_QUALITY_STATES,
  featureStateLabel,
  isAdminFeatureClusterZoom,
  useAdminFeatureClustersInBbox,
  useAdminFeatureDetail,
  useAdminFeaturesInBbox,
  type AdminFeatureMapItem,
  type FeatureKind,
  type FeatureLifecycleState,
  type FeaturePublicationState,
  type FeatureQualityState,
} from "@/api/features";
import { useOpsLiveInvalidation } from "@/api/live";
import { AdminShell } from "@/components/admin-shell";
import { DetailList } from "@/components/detail-list";
import { EmptyState } from "@/components/empty-state";
import { FeatureAssociations } from "@/components/feature-associations";
import { FeatureKindDetailPanel } from "@/components/feature-kind-detail-panel";
import { FeatureStateBadges } from "@/components/feature-state-badges";
import {
  MapDetailOverlay,
  MapFilterBar as FilterBar,
  MapFilterField as FilterField,
  MapKindFilter,
  MapTabs as Tabs,
  MapTabPanel as TabsContent,
  MapViewTabs,
} from "@kor-travel/ui/map-controls";
import { JsonViewer } from "@/components/json-viewer";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { buttonVariants } from "@/components/ui/button-variants";
import {
  DataTable,
  type DataTableColumnMeta,
} from "@/components/ui/data-table";
import { NativeSelect } from "@/components/ui/native-select";
import { NativeSelectOption } from "@/components/ui/native-select-option";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import {
  VWorldFeatureClusters,
  VWorldMapView,
  VWorldServerClusters,
} from "@/components/vworld-map-view";
import { travelGroup, travelOptions } from "@/lib/travel-map";
import { NULL_GLYPH } from "@/lib/format";
import { cn } from "@/lib/utils";
import { isVWorldApiKeyConfigured } from "@/lib/vworld-style";
import {
  DEFAULT_FEATURE_MAP_KINDS,
  useMapStore,
  type FeatureViewMode,
} from "@/state/map";
import { featureKindLabel } from "@/lib/feature-kind-label";

const VWORLD_KEY = process.env.NEXT_PUBLIC_VWORLD_API_KEY;
const AREA_GEOMETRY_MIN_ZOOM = 14;
type AxisFilter<T extends string> = "" | T;

/** 지도/테이블 작업면 높이 — 헤더·툴바를 뺀 뷰포트 비율(고정 rem 오프셋 금지, m6). */
const WORKSPACE_HEIGHT_CLASS = "h-[70dvh] min-h-[28rem]";

interface Bbox {
  min_lon: number;
  min_lat: number;
  max_lon: number;
  max_lat: number;
}

function boundsToBbox(bounds: LngLatBounds): Bbox {
  return {
    min_lon: bounds.getWest(),
    min_lat: bounds.getSouth(),
    max_lon: bounds.getEast(),
    max_lat: bounds.getNorth(),
  };
}

function featureDetailHref(featureId: string): string {
  return `/features/${encodeURIComponent(featureId)}`;
}

/** 필터 툴바 안 접이식 payload 블록(주소/상세/URL) — 제목은 12px/500, 본문은 JsonViewer. */
function PayloadDisclosure({
  label,
  value,
}: {
  label: string;
  value: unknown;
}) {
  return (
    <details className="group/details">
      <summary className="inline-flex h-control-sm cursor-pointer list-none items-center gap-1 rounded-control text-xs font-medium text-text-secondary select-none hover:text-text-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus [&::-webkit-details-marker]:hidden">
        <span
          aria-hidden="true"
          className="w-3 text-text-tertiary group-open/details:hidden"
        >
          +
        </span>
        <span
          aria-hidden="true"
          className="hidden w-3 text-text-tertiary group-open/details:inline"
        >
          −
        </span>
        {label}
      </summary>
      <div className="pt-1">
        <JsonViewer maxHeight="sm" value={value} />
      </div>
    </details>
  );
}

export function FeatureDetailPanel({
  featureId,
  onClose,
}: {
  featureId: string;
  onClose: () => void;
}) {
  const panelRef = useRef<HTMLElement | null>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const entryFrameRef = useRef<number | null>(null);

  useEffect(() => {
    const active = document.activeElement;
    if (active instanceof HTMLElement && !panelRef.current?.contains(active)) {
      openerRef.current = active;
    }
    const frame = requestAnimationFrame(() =>
      panelRef.current?.focus({ preventScroll: true }),
    );
    entryFrameRef.current = frame;
    return () => {
      cancelAnimationFrame(frame);
      entryFrameRef.current = null;
    };
  }, [featureId]);

  function dismiss() {
    if (entryFrameRef.current !== null)
      cancelAnimationFrame(entryFrameRef.current);
    const opener = openerRef.current;
    const target =
      opener?.isConnected && opener !== document.body
        ? opener
        : panelRef.current
            ?.closest(".kt-map-stage")
            ?.querySelector<HTMLElement>(".maplibregl-canvas");
    // 닫기 버튼이 사라지기 전에 원래 마커/지도 탭으로 돌아가 body 포커스 이탈을 막는다.
    target?.focus({ preventScroll: true });
    onClose();
  }

  const adminDetailQuery = useAdminFeatureDetail(featureId);
  const feature = adminDetailQuery.data?.data.feature;
  const sourceProviders = useMemo(() => {
    const sources = adminDetailQuery.data?.data.sources ?? [];
    return Array.from(new Set(sources.map((source) => source.provider))).sort();
  }, [adminDetailQuery.data]);

  const coordinate =
    feature &&
    typeof feature.lon === "number" &&
    typeof feature.lat === "number"
      ? `${feature.lon.toFixed(5)}, ${feature.lat.toFixed(5)}`
      : null;

  return (
    <MapDetailOverlay
      className="flex flex-col gap-3 p-4"
      data-testid="feature-detail-panel"
      aria-label="선택 Feature"
      ref={panelRef}
      onDismiss={dismiss}
    >
      <div className="flex items-start justify-between gap-2 border-b border-border pb-3">
        <div className="flex min-w-0 flex-col gap-0.5">
          <span className="text-2xs font-medium text-text-secondary">
            선택 Feature
          </span>
          <span className="font-mono text-xs break-all text-text-primary slashed-zero">
            {featureId}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          <Link
            aria-label="상세 열기"
            className={cn(
              buttonVariants({ variant: "ghost", size: "icon-sm" }),
            )}
            href={featureDetailHref(featureId)}
          >
            <ExternalLinkIcon />
          </Link>
          <Button
            aria-label="닫기"
            size="icon-sm"
            type="button"
            variant="ghost"
            onClick={dismiss}
          >
            <XIcon />
          </Button>
        </div>
      </div>
      <div className="flex flex-col gap-3">
        {adminDetailQuery.isLoading ? (
          <div aria-busy="true" className="flex flex-col gap-2">
            <Skeleton className="h-5 w-2/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-5/6" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : null}
        {adminDetailQuery.isError ? (
          <Alert variant="destructive">
            <AlertTitle>상세 호출 실패</AlertTitle>
            <AlertDescription>
              {adminDetailQuery.error.message} — 다시 선택하거나 새로고침하세요.
            </AlertDescription>
          </Alert>
        ) : null}
        {feature ? (
          <>
            <div className="flex flex-col gap-2">
              <h2 className="text-md leading-snug font-semibold text-text-primary">
                {feature.name}
              </h2>
              <div className="flex flex-wrap gap-1">
                <Badge variant="neutral">{featureKindLabel(feature.kind)}</Badge>
                <FeatureStateBadges
                  lifecycleState={feature.lifecycle_state}
                  publicationState={feature.publication_state}
                  qualityState={feature.quality_state}
                />
                <Badge variant="outline">{feature.category}</Badge>
              </div>
            </div>
            <DetailList
              items={[
                { label: "좌표", value: coordinate, mono: true },
                {
                  label: "시군구",
                  value: feature.sigungu_code ?? null,
                  mono: true,
                },
                {
                  label: "소스",
                  value: adminDetailQuery.isError ? (
                    <span className="text-destructive">조회 실패</span>
                  ) : sourceProviders.length > 0 ? (
                    <span className="flex flex-wrap gap-1">
                      {sourceProviders.map((provider) => (
                        <Badge
                          key={provider}
                          // 상세 상자가 좁거나 글자가 크면 이름을 줄바꿈한다.
                          className="h-auto min-h-6 max-w-full py-0.5 leading-tight wrap-anywhere whitespace-normal"
                          variant="outline"
                        >
                          {provider}
                        </Badge>
                      ))}
                    </span>
                  ) : null,
                },
              ]}
              layout="inline"
            />
            <PayloadDisclosure label="주소(address)" value={feature.address} />
            <FeatureKindDetailPanel
              compact
              feature={feature}
              featureId={featureId}
            />
            {adminDetailQuery.data ? (
              <FeatureAssociations
                compact
                curations={adminDetailQuery.data.data.curations}
                observations={adminDetailQuery.data.data.sources}
              />
            ) : null}
            <PayloadDisclosure label="상세(detail)" value={feature.detail} />
            <PayloadDisclosure label="URL(urls)" value={feature.urls} />
          </>
        ) : null}
      </div>
    </MapDetailOverlay>
  );
}

function useFeaturesClientController() {
  useOpsLiveInvalidation({ topics: ["feature_update_requests"] });

  const viewport = useMapStore((state) => state.viewport);
  const setViewport = useMapStore((state) => state.setViewport);
  const featureViewMode = useMapStore((state) => state.featureViewMode);
  const setFeatureViewMode = useMapStore((state) => state.setFeatureViewMode);
  const selectedFeatureId = useMapStore((state) => state.selectedFeatureId);
  const setSelectedFeatureId = useMapStore(
    (state) => state.setSelectedFeatureId,
  );
  const activeFeatureKinds = useMapStore((state) => state.activeFeatureKinds);
  const toggleFeatureKind = useMapStore((state) => state.toggleFeatureKind);
  const resetFeatureKinds = useMapStore((state) => state.resetFeatureKinds);

  const [bbox, setBbox] = useState<Bbox | null>(null);
  const [travelFilter, setTravelFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState<string>("");
  const [lifecycleStateFilter, setLifecycleStateFilter] =
    useState<AxisFilter<FeatureLifecycleState>>("");
  const [publicationStateFilter, setPublicationStateFilter] =
    useState<AxisFilter<FeaturePublicationState>>("");
  const [qualityStateFilter, setQualityStateFilter] =
    useState<AxisFilter<FeatureQualityState>>("");
  const kindFilter = useMemo(
    () => Array.from(activeFeatureKinds) as FeatureKind[],
    [activeFeatureKinds],
  );
  const isDefaultKindFilter =
    activeFeatureKinds.size === DEFAULT_FEATURE_MAP_KINDS.length &&
    DEFAULT_FEATURE_MAP_KINDS.every((kind) => activeFeatureKinds.has(kind));

  // 소스(provider) 필터 옵션: feature 선택 시 그 feature가 묶인 provider만, 아니면
  // 전체 provider 목록. 선택이 바뀌어 현재 값이 옵션에 없으면 "모두 보기"로 되돌린다.
  const datasetsQuery = useOpsDatasetCatalog();
  const selectedFeatureAdminDetail = useAdminFeatureDetail(selectedFeatureId);
  const providerOptions = useMemo<string[]>(() => {
    if (selectedFeatureId) {
      const sources = selectedFeatureAdminDetail.data?.data.sources ?? [];
      return Array.from(
        new Set(sources.map((source) => source.provider)),
      ).sort();
    }
    return opsDatasetCatalogOptions(datasetsQuery.data?.data.items ?? []).map(
      (entry) => entry.provider,
    );
  }, [selectedFeatureId, selectedFeatureAdminDetail.data, datasetsQuery.data]);

  // 선택이 바뀌어 저장된 값이 현재 옵션에 없으면, effect로 setState하지 않고
  // 렌더 시점에 "모두 보기"(빈 값)로 환원한다 (react-hooks/set-state-in-effect 회피).
  function deriveFeaturesClientControllerState() {
    const effectiveProvider =
      providerFilter && providerOptions.includes(providerFilter)
        ? providerFilter
        : "";
    const includeFeatureGeometry =
      kindFilter.length === 0 ||
      kindFilter.includes("route") ||
      (kindFilter.includes("area") && viewport.zoom >= AREA_GEOMETRY_MIN_ZOOM);
    const showAreaGeometry = viewport.zoom >= AREA_GEOMETRY_MIN_ZOOM;

    // 저zoom(≤13)에선 개별 feature를 tile로 대량 조회하지 않고 서버측 region 클러스터를
    // 쓴다(#649). 개별 fetch와 클러스터 fetch는 zoom에 따라 상호 배타적으로 enable된다.
    const clusterMode = isAdminFeatureClusterZoom(viewport.zoom);
    return {
      effectiveProvider,
      includeFeatureGeometry,
      showAreaGeometry,
      clusterMode,
    };
  }
  const {
    effectiveProvider,
    includeFeatureGeometry,
    showAreaGeometry,
    clusterMode,
  } = deriveFeaturesClientControllerState();
  const featuresQuery = useAdminFeaturesInBbox(
    {
      ...(bbox ?? { min_lon: 0, min_lat: 0, max_lon: 0, max_lat: 0 }),
      kinds: kindFilter.length > 0 ? kindFilter : undefined,
      ...travelOptions[travelFilter],
      provider: selectedFilterValues(effectiveProvider),
      lifecycleStates: selectedFilterValues(lifecycleStateFilter),
      publicationStates: selectedFilterValues(publicationStateFilter),
      qualityStates: selectedFilterValues(qualityStateFilter),
      includeGeometry: includeFeatureGeometry,
      zoom: viewport.zoom,
    },
    { enabled: bbox !== null && !clusterMode },
  );
  const clustersQuery = useAdminFeatureClustersInBbox(
    {
      ...(bbox ?? { min_lon: 0, min_lat: 0, max_lon: 0, max_lat: 0 }),
      kinds: kindFilter.length > 0 ? kindFilter : undefined,
      ...travelOptions[travelFilter],
      provider: selectedFilterValues(effectiveProvider),
      lifecycleStates: selectedFilterValues(lifecycleStateFilter),
      publicationStates: selectedFilterValues(publicationStateFilter),
      qualityStates: selectedFilterValues(qualityStateFilter),
      zoom: viewport.zoom,
    },
    { enabled: bbox !== null && clusterMode },
  );
  const clusterItems = clustersQuery.data?.data.clusters ?? [];

  const updateViewportFromMap = useCallback(
    (map: MapLibreMap) => {
      const center = map.getCenter();
      setViewport({
        lon: center.lng,
        lat: center.lat,
        zoom: map.getZoom(),
      });
      setBbox(boundsToBbox(map.getBounds()));
    },
    [setViewport],
  );

  const featureItems = featuresQuery.data?.data.items ?? [];
  const [tableSorting, setTableSorting] = useState<SortingState>([
    { id: "name", desc: false },
  ]);
  function selectTravel(value: string) {
    setTravelFilter(value);
    setSelectedFeatureId(null);
    const option = travelOptions[value];
    if (option) {
      const kind = option.travelPlace ? "place" : "route";
      useMapStore.setState({ activeFeatureKinds: new Set([kind]) });
      setProviderFilter("");
    }
    setTableSorting([{ id: option?.geometrySource ? "travel" : "name", desc: false }]);
  }
  const featureColumns = useMemo<ColumnDef<AdminFeatureMapItem, unknown>[]>(
    () => [
      {
        accessorKey: "name",
        header: "이름",
        // 빈 viewport에서도 기본 오름차순 정렬의 다음 클릭은 내림차순이어야 한다.
        sortDescFirst: false,
        sortFn: (rowA, rowB) =>
          rowA.original.name.localeCompare(rowB.original.name, "ko"),
        cell: ({ row }) => (
          <Link
            className="rounded-control font-medium text-brand underline-offset-4 hover:text-brand-hover hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
            href={featureDetailHref(row.original.feature_id)}
            onClick={(event) => event.stopPropagation()}
          >
            {row.original.name}
          </Link>
        ),
      },
      {
        id: "travel",
        accessorFn: travelGroup,
        header: "길·산 / 시설",
        sortDescFirst: false,
        sortFn: (a, b) =>
          (travelGroup(a.original) ?? "").localeCompare(travelGroup(b.original) ?? "", "ko") ||
          a.original.name.localeCompare(b.original.name, "ko", { numeric: true }),
        cell: ({ row }) => {
          const label = travelGroup(row.original);
          return label ? <Badge variant="neutral">{label}</Badge> : NULL_GLYPH;
        },
      },
      {
        accessorKey: "kind",
        header: "종류",
        // 빈 결과와 데이터 로딩 전후에도 정렬 방향을 일관되게 유지한다.
        sortDescFirst: false,
        cell: ({ row }) => <Badge variant="neutral">{featureKindLabel(row.original.kind)}</Badge>,
      },
      {
        id: "state",
        header: "상태 축",
        enableSorting: false,
        cell: ({ row }) => (
          <div className="flex flex-wrap gap-1">
            <FeatureStateBadges
              lifecycleState={row.original.lifecycle_state}
              publicationState={row.original.publication_state}
              qualityState={row.original.quality_state}
            />
          </div>
        ),
      },
      {
        id: "coord",
        header: "좌표",
        enableSorting: false,
        // 소수 다섯 자리 좌표 둘이 들어가는 폭. 기본값(150)이면 글자가 옆 칸으로 나간다.
        size: 176,
        meta: { align: "right" } satisfies DataTableColumnMeta,
        cell: ({ row }) => {
          const { lon, lat } = row.original;
          const coordinate =
            typeof lon === "number" && typeof lat === "number"
              ? `${lon.toFixed(5)}, ${lat.toFixed(5)}`
              : null;
          return (
            <span
              className={cn(
                "font-mono text-xs slashed-zero",
                coordinate !== null
                  ? "text-text-secondary"
                  : "text-text-tertiary",
              )}
            >
              {coordinate ?? NULL_GLYPH}
            </span>
          );
        },
      },
    ],
    [],
  );

  const status = useMemo(() => {
    if (!bbox) return "지도 로딩 중";
    if (clusterMode) {
      if (clustersQuery.isLoading) return "클러스터 로딩 중";
      if (clustersQuery.isError) return "클러스터 호출 실패";
      const regions = clustersQuery.data?.data.clusters.length ?? 0;
      const total = (clustersQuery.data?.data.clusters ?? []).reduce(
        (sum, cluster) => sum + cluster.feature_count,
        0,
      );
      const label = `${regions}개 지역 · ${total.toLocaleString("ko")}건 집계`;
      return clustersQuery.isFetching ? `${label} · 갱신 중` : label;
    }
    if (featuresQuery.isLoading) return "feature 로딩 중";
    if (featuresQuery.isError) return "feature 호출 실패";
    const count = featuresQuery.data?.data.items.length ?? 0;
    return featuresQuery.isFetching
      ? `${count}건 표시 · 갱신 중`
      : `${count}건 표시`;
  }, [bbox, clusterMode, clustersQuery, featuresQuery]);

  // tiled fetch가 일부 tile 잘림/실패를 보고하면(부분 결과) 조용히 누락되지 않도록
  // 작은 affordance를 띄운다(#502 M2). 클러스터 모드는 tiling이 없어 해당 없음.
  const truncated = clusterMode
    ? (clustersQuery.data?.data.truncated ?? false)
    : (featuresQuery.data?.data.truncated ?? false);

  return {
    activeFeatureKinds,
    clusterItems,
    clusterMode,
    clustersQuery,
    effectiveProvider,
    featureColumns,
    featureItems,
    featureViewMode,
    featuresQuery,
    isDefaultKindFilter,
    lifecycleStateFilter,
    providerOptions,
    publicationStateFilter,
    qualityStateFilter,
    travelFilter,
    selectTravel,
    resetFeatureKinds,
    selectedFeatureId,
    setFeatureViewMode,
    setLifecycleStateFilter,
    setProviderFilter,
    setPublicationStateFilter,
    setQualityStateFilter,
    setSelectedFeatureId,
    setTableSorting,
    showAreaGeometry,
    status,
    tableSorting,
    toggleFeatureKind,
    truncated,
    updateViewportFromMap,
    viewport,
  };
}

const FEATURE_KIND_ICONS = {
  place: MapPinnedIcon,
  event: CalendarDaysIcon,
  notice: BellIcon,
  price: FuelIcon,
  route: RouteIcon,
  area: MountainIcon,
};

function FeatureMapToolbar({
  activeFeatureKinds,
  clusterMode,
  clustersQuery,
  effectiveProvider,
  featuresQuery,
  isDefaultKindFilter,
  lifecycleStateFilter,
  providerOptions,
  publicationStateFilter,
  qualityStateFilter,
  travelFilter,
  selectTravel,
  resetFeatureKinds,
  setLifecycleStateFilter,
  setProviderFilter,
  setPublicationStateFilter,
  setQualityStateFilter,
  toggleFeatureKind,
  truncated,
}: Pick<
  ReturnType<typeof useFeaturesClientController>,
  | "activeFeatureKinds"
  | "clusterMode"
  | "clustersQuery"
  | "effectiveProvider"
  | "featuresQuery"
  | "isDefaultKindFilter"
  | "lifecycleStateFilter"
  | "providerOptions"
  | "publicationStateFilter"
  | "qualityStateFilter"
  | "travelFilter"
  | "selectTravel"
  | "resetFeatureKinds"
  | "setLifecycleStateFilter"
  | "setProviderFilter"
  | "setPublicationStateFilter"
  | "setQualityStateFilter"
  | "toggleFeatureKind"
  | "truncated"
>) {
  const selectedStateCount = [
    lifecycleStateFilter,
    publicationStateFilter,
    qualityStateFilter,
  ].filter(Boolean).length;
  return (
    <div className="flex flex-col gap-3">
      <FilterBar>
        <MapKindFilter
          ariaLabel="kind 필터"
          testId="kind-filter"
          options={FEATURE_KINDS.map((kind) => {
            const Icon = FEATURE_KIND_ICONS[kind];
            return {
              value: kind,
              label: featureKindLabel(kind),
              icon: <Icon aria-hidden="true" />,
            };
          })}
          value={Array.from(activeFeatureKinds)}
          onToggle={(kind) => {
            if (travelFilter) selectTravel("");
            toggleFeatureKind(kind as FeatureKind);
          }}
          onReset={() => {
            if (travelFilter) selectTravel("");
            resetFeatureKinds();
          }}
          resetDisabled={isDefaultKindFilter}
          resetTitle={`기본 종류(${DEFAULT_FEATURE_MAP_KINDS.map(featureKindLabel).join("·")})만 선택된 상태입니다`}
        />
        <FilterField htmlFor="travel-filter" label="여행">
          <NativeSelect
            id="travel-filter"
            aria-label="여행 자료 필터"
            size="sm"
            className="w-48 max-w-full"
            value={travelFilter}
            onChange={(event) => selectTravel(event.target.value)}
          >
            <NativeSelectOption value="">여행 필터 없음</NativeSelectOption>
            {Object.keys(travelOptions).map((label) => (
              <NativeSelectOption key={label} value={label}>{label}</NativeSelectOption>
            ))}
          </NativeSelect>
        </FilterField>
        <FilterField htmlFor="feature-provider-filter" label="소스">
          <NativeSelect
            aria-label="소스 필터"
            className="w-44 max-w-full"
            id="feature-provider-filter"
            size="sm"
            value={effectiveProvider}
            onChange={(event) => setProviderFilter(event.target.value)}
          >
            <NativeSelectOption value="">모두 보기</NativeSelectOption>
            {providerOptions.map((provider) => (
              <NativeSelectOption key={provider} value={provider}>
                {provider}
              </NativeSelectOption>
            ))}
          </NativeSelect>
        </FilterField>
        <Popover>
          <PopoverTrigger asChild>
            <Button size="sm" variant="outline">
              <SlidersHorizontalIcon data-icon="inline-start" />
              추가 필터
              {selectedStateCount > 0 ? ` (${selectedStateCount})` : ""}
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            className="w-auto"
            aria-label="Feature 상태 필터"
          >
            <FilterBar className="max-w-44">
              <FilterField htmlFor="feature-lifecycle-filter" label="수명주기">
                <NativeSelect
                  aria-label="수명주기 필터"
                  className="w-44"
                  id="feature-lifecycle-filter"
                  size="sm"
                  value={lifecycleStateFilter}
                  onChange={(event) =>
                    setLifecycleStateFilter(
                      event.target.value as AxisFilter<FeatureLifecycleState>,
                    )
                  }
                >
                  <NativeSelectOption value="">
                    모든 수명주기
                  </NativeSelectOption>
                  {FEATURE_LIFECYCLE_STATES.map((value) => (
                    <NativeSelectOption key={value} value={value}>
                      {featureStateLabel("lifecycle", value)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </FilterField>
              <FilterField
                htmlFor="feature-publication-filter"
                label="공개 상태"
              >
                <NativeSelect
                  aria-label="공개 상태 필터"
                  className="w-44"
                  id="feature-publication-filter"
                  size="sm"
                  value={publicationStateFilter}
                  onChange={(event) =>
                    setPublicationStateFilter(
                      event.target.value as AxisFilter<FeaturePublicationState>,
                    )
                  }
                >
                  <NativeSelectOption value="">
                    모든 공개 상태
                  </NativeSelectOption>
                  {FEATURE_PUBLICATION_STATES.map((value) => (
                    <NativeSelectOption key={value} value={value}>
                      {featureStateLabel("publication", value)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </FilterField>
              <FilterField htmlFor="feature-quality-filter" label="품질 상태">
                <NativeSelect
                  aria-label="품질 상태 필터"
                  className="w-44"
                  id="feature-quality-filter"
                  size="sm"
                  value={qualityStateFilter}
                  onChange={(event) =>
                    setQualityStateFilter(
                      event.target.value as AxisFilter<FeatureQualityState>,
                    )
                  }
                >
                  <NativeSelectOption value="">
                    모든 품질 상태
                  </NativeSelectOption>
                  {FEATURE_QUALITY_STATES.map((value) => (
                    <NativeSelectOption key={value} value={value}>
                      {featureStateLabel("quality", value)}
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
              </FilterField>
            </FilterBar>
            <nav
              aria-label="관련 지도 작업"
              className="mt-3 flex flex-col gap-2 border-t border-border pt-3"
            >
              <Link
                className={cn(
                  buttonVariants({ variant: "outline", size: "sm" }),
                )}
                href="/curated-features"
              >
                <MapPinnedIcon data-icon="inline-start" />
                큐레이션 지도
              </Link>
              <Link
                className={cn(
                  buttonVariants({ variant: "outline", size: "sm" }),
                )}
                href="/admin/features/dedup-reviews"
              >
                <GitCompareArrowsIcon data-icon="inline-start" />
                중복 검토
              </Link>
            </nav>
          </PopoverContent>
        </Popover>
      </FilterBar>

      {!clusterMode && featuresQuery.isError ? (
        <Alert variant="destructive">
          <AlertTitle>feature 호출 실패</AlertTitle>
          <AlertDescription>
            {featuresQuery.error.message} — 지도를 조금 움직이거나 필터를 바꾸면
            다시 조회합니다.
          </AlertDescription>
        </Alert>
      ) : null}
      {clusterMode && clustersQuery.isError ? (
        <Alert variant="destructive">
          <AlertTitle>클러스터 호출 실패</AlertTitle>
          <AlertDescription>
            {clustersQuery.error.message} — 지도를 조금 움직이거나 필터를 바꾸면
            다시 조회합니다.
          </AlertDescription>
        </Alert>
      ) : null}
      {truncated ? (
        <div className="flex flex-wrap items-center gap-2">
          <Badge data-testid="features-partial-indicator" variant="warning">
            부분 결과
          </Badge>
          <span className="text-2xs text-text-secondary">
            결과가 서버 상한에서 잘렸습니다 — 더 확대해 범위를 좁히세요.
          </span>
        </div>
      ) : null}
    </div>
  );
}

function FeatureMapWorkspace({
  clusterScope,
  clusterItems,
  clusterMode,
  clustersQuery,
  featureColumns,
  featureItems,
  featureViewMode,
  featuresQuery,
  selectedFeatureId,
  setFeatureViewMode,
  setSelectedFeatureId,
  setTableSorting,
  showAreaGeometry,
  status,
  tableSorting,
  truncated,
  updateViewportFromMap,
  viewport,
}: Pick<
  ReturnType<typeof useFeaturesClientController>,
  | "clusterItems"
  | "clusterMode"
  | "clustersQuery"
  | "featureColumns"
  | "featureItems"
  | "featureViewMode"
  | "featuresQuery"
  | "selectedFeatureId"
  | "setFeatureViewMode"
  | "setSelectedFeatureId"
  | "setTableSorting"
  | "showAreaGeometry"
  | "status"
  | "tableSorting"
  | "truncated"
  | "updateViewportFromMap"
  | "viewport"
> & { clusterScope: string }) {
  const activeQuery = clusterMode ? clustersQuery : featuresQuery;
  // 서버 상한에서 잘린 목록은 일부뿐이라 열 정렬을 끈다.
  const unsortedColumns = useMemo(
    () => featureColumns.map((column) => ({ ...column, enableSorting: false })),
    [featureColumns],
  );
  const mapItems = useMemo(() => featureItems.map((item) => {
    const group = travelGroup(item);
    if (!group) return item;
    return {
      ...item,
      name: group + " · " + item.name,
      marker_icon: item.is_eutteum ? "star" : item.marker_icon,
    };
  }), [featureItems]);
  return (
    <div className="flex flex-col gap-4">
      {/* 지도 탭은 Enter/Space로 확정한다. 포커스 이동만으로 지도를 열어 상세 포커스를 빼앗지 않는다. */}
      <Tabs
        activationMode="manual"
        className="min-h-0"
        value={featureViewMode}
        onValueChange={(value) => setFeatureViewMode(value as FeatureViewMode)}
      >
        {/*
         * 좌표 readout은 탭 헤더 행에 둔다(지도/테이블 두 탭 모두에서 보임 — 테이블도 지도 bounds로
         * 필터되므로 현재 viewport가 두 뷰의 공통 컨텍스트다). e2e는 "center … · z N"을 읽는다
         * (e2e/live/features-map.live.spec.ts · features-map-input-roundtrip.live.spec.ts).
         */}
        <MapViewTabs
          listValue="table"
          listLabel="테이블"
          viewport={{
            longitude: viewport.lon,
            latitude: viewport.lat,
            zoom: viewport.zoom,
          }}
          status={
            <Badge
              variant={
                (clusterMode ? clustersQuery.isError : featuresQuery.isError)
                  ? "destructive"
                  : "neutral"
              }
            >
              {status}
            </Badge>
          }
        />

        <TabsContent className="min-h-0" value="map">
          <div
            className={cn(
              "kt-map-stage rounded-panel border border-border bg-surface-subtle",
              WORKSPACE_HEIGHT_CLASS,
            )}
          >
            <VWorldMapView
              apiKey={VWORLD_KEY}
              center={[viewport.lon, viewport.lat]}
              className="absolute inset-0 h-full w-full"
              navigation
              scale
              testId="map-canvas-container"
              clusterResult={{
                scope: clusterScope, viewport, failed: activeQuery.isError,
                ready: activeQuery.isSuccess && !activeQuery.isPlaceholderData && activeQuery.fetchStatus === "idle",
              }}
              zoom={viewport.zoom}
              onLoad={updateViewportFromMap}
              onMoveEnd={updateViewportFromMap}
            >
              {clusterMode ? (
                <VWorldServerClusters
                  clusters={clusterItems}
                  selectedFeatureId={selectedFeatureId}
                  onSelectFeature={setSelectedFeatureId}
                />
              ) : (
                <VWorldFeatureClusters
                  features={mapItems}
                  selectedFeatureId={selectedFeatureId}
                  showAreaGeometry={showAreaGeometry}
                  onSelectFeature={setSelectedFeatureId}
                />
              )}
            </VWorldMapView>
            {/* 지도 위 status strip: 클러스터 모드일 때만 뜨는 한 줄 안내(m6). 좌표 readout은 탭 헤더 행. */}
            {clusterMode ? (
              <div className="pointer-events-none absolute top-3 left-3 z-10 max-w-[calc(100%-6rem)]">
                <span className="rounded-control border border-border bg-card px-2 py-1 text-2xs text-text-secondary">
                  지역 클러스터 뷰 · 확대하면 개별 feature가 표시됩니다
                </span>
              </div>
            ) : null}
            {selectedFeatureId ? (
              <FeatureDetailPanel
                featureId={selectedFeatureId}
                onClose={() => setSelectedFeatureId(null)}
              />
            ) : null}
          </div>
        </TabsContent>

        <TabsContent value="table">
          {clusterMode ? (
            <EmptyState
              description={`지도를 확대(zoom ${FEATURE_CLUSTER_MAX_ZOOM + 1}+)하면 개별 feature 목록이 표시됩니다.`}
              framed
              title="저zoom에서는 개별 feature 대신 지역 클러스터로 집계됩니다."
            />
          ) : (
            <DataTable
              ariaLabel={truncated ? "feature" : "이름순 feature"}
              columns={truncated ? unsortedColumns : featureColumns}
              containerClassName={WORKSPACE_HEIGHT_CLASS}
              data={featureItems}
              emptyState={{
                title: "표시할 feature가 없습니다.",
                description:
                  "현재 지도 범위와 종류·소스·상태 축 필터에 맞는 feature가 없습니다 — 지도를 이동하거나 필터를 넓혀 보세요.",
              }}
              estimateRowSize={41}
              getRowId={(feature) => feature.feature_id}
              isLoading={featuresQuery.isLoading}
              isRowActive={(feature) =>
                feature.feature_id === selectedFeatureId
              }
              manualSorting={false}
              onRowClick={(feature) => setSelectedFeatureId(feature.feature_id)}
              onSortingChange={setTableSorting}
              sorting={truncated ? [] : tableSorting}
              virtualized
            />
          )}
        </TabsContent>
      </Tabs>

      {!isVWorldApiKeyConfigured(VWORLD_KEY) ? (
        <Alert>
          <AlertTitle>VWorld key 미설정</AlertTitle>
          <AlertDescription>
            NEXT_PUBLIC_VWORLD_API_KEY 미설정 상태라 회색 배경으로 표시합니다.
            마커와 bbox 조회는 계속 동작합니다.
          </AlertDescription>
        </Alert>
      ) : null}
    </div>
  );
}

function FeaturesClientView({
  activeFeatureKinds,
  clusterItems,
  clusterMode,
  clustersQuery,
  effectiveProvider,
  featureColumns,
  featureItems,
  featureViewMode,
  featuresQuery,
  isDefaultKindFilter,
  lifecycleStateFilter,
  providerOptions,
  publicationStateFilter,
  qualityStateFilter,
  travelFilter,
  selectTravel,
  resetFeatureKinds,
  selectedFeatureId,
  setFeatureViewMode,
  setLifecycleStateFilter,
  setProviderFilter,
  setPublicationStateFilter,
  setQualityStateFilter,
  setSelectedFeatureId,
  setTableSorting,
  showAreaGeometry,
  status,
  tableSorting,
  toggleFeatureKind,
  truncated,
  updateViewportFromMap,
  viewport,
}: ReturnType<typeof useFeaturesClientController>) {
  return (
    <AdminShell
      help="현재 지도 범위의 Feature를 종류·소스·상태로 걸러 봅니다. 추가 필터에서 수명주기·공개·품질 상태를 선택할 수 있습니다."
      helpVariant="info"
      compact
      title="Feature 지도"
    >
      <div className="flex flex-col gap-2">
        <FeatureMapToolbar
          activeFeatureKinds={activeFeatureKinds}
          clusterMode={clusterMode}
          clustersQuery={clustersQuery}
          effectiveProvider={effectiveProvider}
          featuresQuery={featuresQuery}
          isDefaultKindFilter={isDefaultKindFilter}
          lifecycleStateFilter={lifecycleStateFilter}
          providerOptions={providerOptions}
          publicationStateFilter={publicationStateFilter}
          travelFilter={travelFilter}
          selectTravel={selectTravel}
          qualityStateFilter={qualityStateFilter}
          resetFeatureKinds={resetFeatureKinds}
          setLifecycleStateFilter={setLifecycleStateFilter}
          setProviderFilter={setProviderFilter}
          setPublicationStateFilter={setPublicationStateFilter}
          setQualityStateFilter={setQualityStateFilter}
          toggleFeatureKind={toggleFeatureKind}
          truncated={truncated}
        />

        <FeatureMapWorkspace
          clusterScope={JSON.stringify([[...activeFeatureKinds], effectiveProvider, travelFilter,
            lifecycleStateFilter, publicationStateFilter, qualityStateFilter, selectedFeatureId])}
          clusterItems={clusterItems}
          clusterMode={clusterMode}
          clustersQuery={clustersQuery}
          status={status}
          featureColumns={featureColumns}
          featureItems={featureItems}
          featureViewMode={featureViewMode}
          featuresQuery={featuresQuery}
          selectedFeatureId={selectedFeatureId}
          setFeatureViewMode={setFeatureViewMode}
          setSelectedFeatureId={setSelectedFeatureId}
          setTableSorting={setTableSorting}
          showAreaGeometry={showAreaGeometry}
          tableSorting={tableSorting}
          truncated={truncated}
          updateViewportFromMap={updateViewportFromMap}
          viewport={viewport}
        />
      </div>
    </AdminShell>
  );
}

export function FeaturesClient() {
  const controller = useFeaturesClientController();
  return <FeaturesClientView {...controller} />;
}

/** 선택되지 않은 필터를 요청 필드에서 빼고 선택된 축만 API 배열로 변환한다. */
function selectedFilterValues<T extends string>(
  value: T | "",
): T[] | undefined {
  return value ? [value] : undefined;
}
