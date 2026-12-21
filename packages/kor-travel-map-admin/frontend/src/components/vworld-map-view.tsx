// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (map) · design-system: design.md · designed-as-app

import {
  createMarkerElement,
  resolveMarkerColor,
} from "@kor-travel-map/map-marker-react";
import {
  MAP_MARKERS,
  clusterFlyZoom,
} from "@kor-travel/ui/map-markers";
import {
  DEFAULT_MAPLIBRE_WORKER_URL,
  MapStatusOverlay,
  mapStatusFallback,
  useMapBasemap,
  useMapRetry,
} from "@kor-travel/ui/map-engine";
import { MapMarkerSkipLink, MapMarkerSkipTarget, useClusterZoomAnnouncement } from "@kor-travel/ui/map-marker-skip";
import {
  focusClusterCanvas,
  MapOverlapPicker,
  sumClusterCounts,
  updateClusterBubble,
} from "@kor-travel/ui/map-presentation";
// maplibre-gl 6은 default export를 없앴다(보안 권고 GHSA-jrc7-96c5-q579 대응으로
// 5.x에서 올라왔다). 이 파일은 `maplibregl`을 값(`new maplibregl.Marker`)과
// 타입 네임스페이스(`maplibregl.GeoJSONSource`) 양쪽으로 쓰므로 namespace
// import가 정확한 대체다 — 이름을 하나씩 풀면 같은 이름이 값과 타입 두 자리에서
// 각각 필요해진다.
import * as maplibregl from "maplibre-gl";
import type {
  Map as MapLibreMap,
  Marker as MapLibreMarker,
  Popup as MapLibrePopup,
} from "maplibre-gl";
import {
  useEffect,
  useEffectEvent,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { FEATURE_CLUSTER_MAX_ZOOM } from "@/api/features";
import {
  priceMarkerLabel,
  type ClusterPriceSummaryPoint,
} from "@/lib/price-marker-label";
import { scheduleKstMidnightTicks } from "@/lib/price-freshness";
import { isVWorldApiKeyConfigured, keylessMapStyle } from "@/lib/vworld-style";
import {
  ClusterLayer,
  type ClusterPoint,
  VWorldMapView as SharedVWorldMapView,
  useMap,
  type VWorldLayerType,
} from "vworld-map-web";

//: **worker를 정적 파일에서 띄운다.** Next 16 production 빌드는 Turbopack이고,
//: Turbopack은 URL import를 해시된 단일 asset으로 내보내며 형제 파일을 함께
//: 내보내지 않는다. maplibre 6의 worker(`maplibre-gl-worker.mjs`)는
//: `maplibre-gl-shared.mjs`를 상대 경로로 import하는데, 기본 경로인 blob URL
//: 에서는 그 import를 풀 수 없어 worker가 **조용히** 죽는다 — 생성자는
//: 성공하고 에러도 나지 않으며 메시지만 영원히 돌아오지 않는다.
//:
//: prod 실측(2026-09-18 n150): 그 상태에서 GeoJSON source가 tile을 하나도
//: 만들지 못해 `isSourceLoaded()`가 영원히 false이고, 그래서
//: `isStyleLoaded()`도 false가 되어 아래 `updateMarkers`가 매번 조기 반환했다.
//: **zoom 14 이상에서 마커가 한 개도 그려지지 않았다**(API는 정상적으로
//: item을 돌려줬고 source `_data`에도 들어 있었다). raster는 worker를 쓰지
//: 않아 멀쩡했기 때문에 '지도는 나오는데 feature만 사라진다'로 보였다.
//:
//: 파일은 공용 `@kor-travel/ui/copy-maplibre-worker.mjs`가 `predev`/`prebuild`에서
//: `public/maplibre/`로 복사하고, 경로는 공용 `DEFAULT_MAPLIBRE_WORKER_URL`
//: (`/maplibre/maplibre-gl-worker.mjs`)이다(상류 문서의 Turbopack 절). 이 호출은 지도를
//: 만들기 전에 한 번만 돌면 되므로 모듈 스코프에 둔다. 지도 생성 자체는
//: upstream VWorldMapView가 맡는다.
maplibregl.setWorkerUrl(DEFAULT_MAPLIBRE_WORKER_URL);

// 같은 style 참조를 유지해 무관한 재렌더가 upstream setStyle/소스 재생성을 일으키지 않는다.
const UNCONFIGURED_MAP_STYLE = keylessMapStyle();

//: 엔진이 스타일(`style.load`)까지 기다리는 상한. 넘으면 공용 판이 `load-timeout`을 보인다. 스타일 뒤
//: 타일이 멈추는 경우는 로딩 판의 지연 안내(`slowAfterMs`, 기본 20초)가 맡는다.
const MAP_LOAD_TIMEOUT_MS = 15_000;

const CLUSTER_SOURCE_ID = "kor-feature-clusters";
const GEOMETRY_SOURCE_ID = "kor-feature-geometries";
const AREA_FILL_LAYER_ID = `${GEOMETRY_SOURCE_ID}-area-fill`;
const AREA_OUTLINE_LAYER_ID = `${GEOMETRY_SOURCE_ID}-area-outline`;
const ROUTE_LINE_LAYER_ID = `${GEOMETRY_SOURCE_ID}-route-line`;
const GEOMETRY_LAYER_IDS = [
  AREA_FILL_LAYER_ID,
  AREA_OUTLINE_LAYER_ID,
  ROUTE_LINE_LAYER_ID,
] as const;

interface VWorldMapViewProps {
  apiKey: string | undefined;
  center: [number, number];
  zoom: number;
  layerType?: VWorldLayerType;
  maxZoom?: number;
  minZoom?: number;
  // navigation/scale 제어는 upstream public props로 전달한다.
  navigation?: boolean;
  scale?: boolean;
  className?: string;
  style?: CSSProperties;
  testId?: string;
  children?: ReactNode;
  onClick?: (event: maplibregl.MapMouseEvent) => void;
  onContextMenu?: (event: maplibregl.MapMouseEvent) => void;
  onLongPress?: (event: {
    lngLat: maplibregl.LngLat;
    originalEvent: PointerEvent;
  }) => void;
  onLoad?: (map: MapLibreMap) => void;
  onMoveEnd?: (map: MapLibreMap) => void;
  clusterResult?: ClusterResult;
  onError?: (event: maplibregl.ErrorEvent) => void;
}

/** 지도 생명주기와 스타일은 검증된 upstream 산출물에 위임한다. */
export function VWorldMapView({
  apiKey,
  center,
  zoom,
  layerType = "Base",
  maxZoom = 22,
  minZoom = 6,
  navigation = false,
  scale = false,
  className,
  style,
  testId,
  children,
  onClick,
  onContextMenu,
  onLongPress,
  onLoad,
  onMoveEnd,
  clusterResult,
  onError,
}: VWorldMapViewProps) {
  const skipId = useId();
  const basemap = useMapBasemap({ initialLayer: layerType });
  const containerRef = useRef<HTMLDivElement | null>(null);
  const configuredKey = isVWorldApiKeyConfigured(apiKey) ? apiKey.trim() : "";
  // 지연 안내의 "다시 시도"는 지도만 다시 만든다(attempt가 엔진 key).
  const { attempt, retry } = useMapRetry();
  // 공용 판(`MapStatusOverlay`)은 position:absolute로 가장 가까운 위치 지정 조상을 덮는다 — 이 영역이 그 조상이다.
  // 호출자가 이미 위치를 정했으면(지도 화면은 `absolute inset-0`) 그대로 두고, 아니면 relative를 준다.
  // tabIndex=-1: 다시 시도 뒤 판이 사라질 때 초점이 이 영역으로 돌아온다.
  const positioned =
    style?.position !== undefined ||
    /(^|\s)(absolute|relative|fixed|sticky)(\s|$)/.test(className ?? "");
  return (
    <div
      ref={containerRef}
      role="region"
      aria-label="지도"
      tabIndex={-1}
      className={className}
      data-testid={testId}
      style={{
        ...(positioned ? null : { position: "relative" as const }),
        ...style,
        touchAction: onLongPress ? "none" : style?.touchAction,
      }}
    >
      <MapMarkerSkipLink targetId={skipId} label="지도 건너뛰기" />
      <SharedVWorldMapView
        key={attempt}
        apiKey={configuredKey}
        mapStyle={configuredKey ? undefined : UNCONFIGURED_MAP_STYLE}
        center={center}
        zoom={zoom}
        {...basemap.mapProps}
        minZoom={minZoom}
        maxZoom={maxZoom}
        navigation={navigation}
        scale={scale}
        geolocate={false}
        animateCameraChanges={false}
        onClick={onClick}
        onContextMenu={onContextMenu}
        onLoad={(map) => {
          const node = containerRef.current as
            | (HTMLDivElement & { _maplibreMap?: MapLibreMap })
            | null;
          if (node) node._maplibreMap = map;
          onLoad?.(map);
        }}
        onMoveEnd={(event) => onMoveEnd?.(event.target)}
        onError={onError}
        // 키 없는 배경(`mapStyle`)을 쓰므로 `missing-api-key`는 오지 않는다. 원본 오류·URL(키가 경로 조각에
        // 있다)은 판에 그리지 않는다 — 기록이 필요해지면 `createMapStatusFallback({ onFailure })`로 code만 남긴다.
        loadTimeoutMs={MAP_LOAD_TIMEOUT_MS}
        loadingSkeleton={<MapStatusOverlay state="loading" onRetry={retry} />}
        errorFallback={mapStatusFallback}
      >
        <MapLongPress onLongPress={onLongPress} />
        {clusterResult && <ClusterZoomStatus {...clusterResult} />}
        {children}
      </SharedVWorldMapView>
      <MapMarkerSkipTarget id={skipId} />
      {configuredKey ? basemap.controls : null}
    </div>
  );
}

/** 장소 입력의 길게 누르기 정책만 앱에 남긴다. */
function MapLongPress({
  onLongPress,
}: Pick<VWorldMapViewProps, "onLongPress">) {
  const map = useMap();
  const callback = useRef(onLongPress);
  useLayoutEffect(() => {
    callback.current = onLongPress;
  }, [onLongPress]);
  useEffect(() => {
    if (!map) return;
    const node = map.getContainer();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let pointer: {
      id: number;
      x: number;
      y: number;
      event: PointerEvent;
    } | null = null;
    const clear = () => {
      clearTimeout(timer);
      pointer = null;
    };
    const down = (event: PointerEvent) => {
      if (event.pointerType === "mouse" || !callback.current) return;
      clear();
      pointer = {
        id: event.pointerId,
        x: event.clientX,
        y: event.clientY,
        event,
      };
      timer = setTimeout(() => {
        if (!pointer) return;
        const rect = node.getBoundingClientRect();
        callback.current?.({
          lngLat: map.unproject([
            pointer.event.clientX - rect.left,
            pointer.event.clientY - rect.top,
          ]),
          originalEvent: pointer.event,
        });
        clear();
      }, 600);
    };
    const move = (event: PointerEvent) => {
      if (!pointer || event.pointerId !== pointer.id) return;
      if (
        Math.abs(event.clientX - pointer.x) > 12 ||
        Math.abs(event.clientY - pointer.y) > 12
      )
        clear();
      else pointer.event = event;
    };
    const end = (event: PointerEvent) => {
      if (pointer?.id === event.pointerId) clear();
    };
    node.addEventListener("pointerdown", down);
    node.addEventListener("pointermove", move);
    node.addEventListener("pointerup", end);
    node.addEventListener("pointercancel", end);
    node.addEventListener("pointerleave", end);
    return () => {
      clear();
      node.removeEventListener("pointerdown", down);
      node.removeEventListener("pointermove", move);
      node.removeEventListener("pointerup", end);
      node.removeEventListener("pointercancel", end);
      node.removeEventListener("pointerleave", end);
    };
  }, [map]);
  return null;
}

/**
 * 마커 색 토큰 지원(design.md §Theme — 페이지 코드는 raw hex 대신 `var(--compare-a/b)`를 넘긴다).
 * `@kor-travel-map/map-marker-react`의 resolveMarkerColor는 hex/팔레트 키만 알므로,
 * `var(--…)` 참조는 그대로 DOM inline style에 넘겨 브라우저가 :root 토큰으로 해석하게 한다.
 * (WebGL geometry paint는 CSS 변수를 못 읽으므로 서버 팔레트 키/hex 경로는 그대로 둔다.)
 */
function isCssVariableColor(value: string | null | undefined): value is string {
  return typeof value === "string" && value.trim().startsWith("var(");
}

function markerColorValue(markerColor: string | null | undefined): string {
  if (isCssVariableColor(markerColor)) return markerColor.trim();
  return resolveMarkerColor(markerColor ?? null);
}

/** createMarkerElement가 var() 색을 기본색으로 떨어뜨린 경우 배경을 토큰 참조로 되돌린다. */
function applyTokenMarkerColor(
  element: HTMLElement,
  markerColor: string | null | undefined,
): void {
  if (isCssVariableColor(markerColor)) {
    element.style.background = markerColor.trim();
  }
}

/** 선택 강조 outline — 불투명 focus 토큰(구 `hsl(var(--primary))`는 oklch 토큰과 호환되지 않는다). */
const SELECTED_OUTLINE = "3px solid var(--focus)";

/**
 * 지도 위 DOM 요소를 키보드로도 고를 수 있는 버튼으로 만든다. Tab으로 포커스하고 Enter/Space가
 * click과 같은 동작을 한다. `role="button"`을 다는 마커·클러스터·라벨은 모두 이것으로 묶는다 —
 * 포커스할 수 없는 버튼은 키보드 사용자에게 없는 것과 같다. click은 지도까지 전파하지 않는다
 * (마커 선택이 지도 click으로도 처리되지 않게). 포커스 링은 globals.css의 `:focus-visible`이 그린다.
 * 반환값은 두 listener를 떼는 함수다(요소를 재사용하는 풀이 쓴다).
 */
function bindSelection(
  element: HTMLElement,
  onSelect: (event: MouseEvent) => void,
): () => void {
  element.tabIndex = 0;
  element.style.cursor = "pointer";
  element.setAttribute("role", "button");
  const handleClick = (event: MouseEvent) => {
    event.preventDefault();
    event.stopPropagation();
    onSelect(event);
  };
  const handleKeyDown = (event: KeyboardEvent) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    event.stopPropagation();
    element.click();
  };
  element.addEventListener("click", handleClick);
  element.addEventListener("keydown", handleKeyDown);
  return () => {
    element.removeEventListener("click", handleClick);
    element.removeEventListener("keydown", handleKeyDown);
  };
}

interface VWorldMarkerProps {
  lngLat: [number, number];
  markerIcon?: string | null;
  markerColor?: string | null;
  selected?: boolean;
  size?: number;
  title?: string;
  onClick?: () => void;
}

export function VWorldMarker({
  lngLat,
  markerIcon,
  markerColor,
  selected = false,
  size = MAP_MARKERS.placeSize,
  title,
  onClick,
}: VWorldMarkerProps) {
  const map = useMap();
  const markerRef = useRef<MapLibreMarker | null>(null);
  const elementRef = useRef<ReturnType<typeof createMarkerElement> | null>(
    null,
  );
  const onClickRef = useRef(onClick);
  const clickable = onClick !== undefined;
  const [lng, lat] = lngLat;
  const positionRef = useRef<[number, number]>([lng, lat]);

  useLayoutEffect(() => {
    onClickRef.current = onClick;
    positionRef.current = [lng, lat];
  });

  // 마커 DOM은 map 또는 시각 속성(icon/color/size/title)이 바뀔 때만 재생성한다.
  // lngLat(매 렌더 새 배열)·selected는 deps에서 빼고 아래 효과로 갱신해, 패닝/줌/선택마다
  // 전체 마커가 teardown+recreate되던 churn(#469 리뷰)을 막는다.
  useEffect(() => {
    if (map === null) return;

    // click은 bindSelection 하나로만 단다(공용 factory의 onClick까지 주면 두 번 불린다).
    const element = createMarkerElement({
      markerIcon,
      markerColor,
      size,
      title,
    });
    element.style.boxSizing = "border-box";
    if (size === MAP_MARKERS.placeSize) element.style.fontSize = `${MAP_MARKERS.placeIconSize}px`;
    applyTokenMarkerColor(element, markerColor);
    if (clickable) {
      element.setAttribute("aria-label", title ?? "Feature marker");
      bindSelection(element, () => onClickRef.current?.());
    }
    elementRef.current = element;

    const marker = new maplibregl.Marker({ element })
      .setLngLat(positionRef.current)
      .addTo(map);
    markerRef.current = marker;

    return () => {
      marker.remove();
      markerRef.current = null;
      elementRef.current = null;
    };
  }, [clickable, map, markerIcon, markerColor, size, title]);

  // 위치 이동은 마커 재생성 없이 setLngLat로만 반영.
  useEffect(() => {
    markerRef.current?.setLngLat([lng, lat]);
  }, [lng, lat]);

  // 선택 상태는 기존 element에 outline만 토글(전체 재생성 없이).
  useEffect(() => {
    const element = elementRef.current;
    if (element === null) return;
    if (selected) {
      element.style.outline = SELECTED_OUTLINE;
      element.style.outlineOffset = "2px";
    } else {
      element.style.outline = "";
      element.style.outlineOffset = "";
    }
  }, [selected]);

  return null;
}

/** 선택 강조: 기존 element에 outline만 토글(마커 재생성 없이). VWorldMarker와 동일 룩. */
function setSelectedOutline(element: HTMLElement, selected: boolean): void {
  if (selected) {
    element.style.outline = SELECTED_OUTLINE;
    element.style.outlineOffset = "2px";
  } else {
    element.style.outline = "";
    element.style.outlineOffset = "";
  }
}

function setClusterCount(element: HTMLElement, count: number) {
  if (element.dataset.featureCount === String(count)) return;
  updateClusterBubble(element, {
    count, unit: "건", label: quantity => `feature 클러스터 ${quantity} — 눌러 확대`,
  });
}

function createClusterElement(count: number): HTMLDivElement {
  const element = document.createElement("div");
  setClusterCount(element, count);
  return element;
}

interface ClusterResult {
  scope: string;
  viewport: { lon: number; lat: number; zoom: number };
  ready: boolean;
  failed: boolean;
}

// 서버 묶음에서 개별 지점으로 전환해도 이동과 최종 조회의 연결은 유지한다.
export function ClusterZoomStatus({ scope, viewport, ready, failed }: ClusterResult) {
  const map = useMap();
  const { begin, status } = useClusterZoomAnnouncement(scope);
  const [arrival, setArrival] = useState<{
    task: ReturnType<typeof begin>; range: string;
  } | null>(null);
  useLayoutEffect(() => {
    if (!map) return;
    type Target = { center: [number, number]; zoom: number };
    let pending: { task: ReturnType<typeof begin>; target: Target } | undefined;
    const start = (event: object) => {
      pending?.task.cancel();
      setArrival(null);
      const target = (event as { featureExpansion?: Target }).featureExpansion;
      pending = target ? { task: begin(), target } : undefined;
    };
    const finish = (event: object) => {
      if (!pending || pending.target !== (event as { featureExpansion?: Target }).featureExpansion) return;
      const { task, target } = pending;
      const { lng, lat } = map.getCenter();
      if (Math.abs(map.getZoom() - target.zoom) > 1e-6 ||
          Math.abs(lng - target.center[0]) > 1e-5 || Math.abs(lat - target.center[1]) > 1e-5) {
        task.cancel();
        return;
      }
      const range = JSON.stringify([lng, lat, map.getZoom()]);
      task.moved(range);
      setArrival({ task, range });
    };
    map.on("movestart", start);
    map.on("moveend", finish);
    return () => {
      pending?.task.cancel();
      map.off("movestart", start);
      map.off("moveend", finish);
    };
  }, [map, begin]);

  const range = JSON.stringify([viewport.lon, viewport.lat, viewport.zoom]);
  useEffect(() => {
    if (!map || !arrival || arrival.range !== range) return;
    if (failed) return arrival.task.cancel();
    if (!ready) return;
    // 새 조회의 source 교체와 마커 풀 갱신이 끝난 프레임에서만 실제 표시를 센다.
    let frame = 0;
    const read = () => {
      if (map.isMoving() || !map.loaded()) return;
      const root = map.getContainer();
      const bounds = root.getBoundingClientRect();
      if (!bounds.width || !bounds.height) return;
      let points = 0;
      let clusters = 0;
      for (const marker of root.querySelectorAll<HTMLElement>(
        ".maplibregl-marker[data-feature-id], .maplibregl-marker[data-kt-map-bubble]",
      )) {
        const box = marker.getBoundingClientRect();
        if (!box.width || !box.height || box.right <= bounds.left || box.left >= bounds.right ||
            box.bottom <= bounds.top || box.top >= bounds.bottom ||
            marker.checkVisibility?.({ visibilityProperty: true, opacityProperty: true }) === false) continue;
        if (marker.hasAttribute("data-kt-map-bubble")) clusters++;
        else points++;
      }
      arrival.task.displayed(range, { points, clusters });
      map.off("idle", schedule);
    };
    function schedule() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => { frame = requestAnimationFrame(read); });
    }
    map.on("idle", schedule);
    schedule();
    return () => {
      map.off("idle", schedule);
      cancelAnimationFrame(frame);
    };
  }, [map, arrival, range, ready, failed]);
  return status;
}

function zoomIntoCluster(
  map: MapLibreMap,
  trigger: HTMLElement,
  center: [number, number],
  expansion?: number,
) {
  const current = map.getZoom();
  const zoom = Math.min(map.getMaxZoom(), clusterFlyZoom(current, expansion));
  if (zoom <= current) return false;
  // 확대 시 사라질 버튼에 아직 초점이 있을 때만 지도에서 키보드 탐색을 이어 간다.
  focusClusterCanvas(trigger, map.getCanvas());
  map.easeTo({ center, zoom }, { featureExpansion: { center, zoom } });
  return true;
}

export interface ClusterFeatureInput {
  feature_id: string;
  name: string;
  kind: string;
  category?: string | null;
  lon: number | null;
  lat: number | null;
  marker_icon?: string | null;
  marker_color?: string | null;
  geometry?: unknown;
  area_square_meters?: number | null;
  price_summary?: readonly ClusterPriceSummaryPoint[] | null;
}

type GeometryFeatureKind = "route" | "area";
type FeatureMapGeometry =
  | GeoJSON.LineString
  | GeoJSON.MultiLineString
  | GeoJSON.Polygon
  | GeoJSON.MultiPolygon;
type FeatureGeometryProperties = {
  feature_id: string;
  name: string;
  kind: GeometryFeatureKind;
  category: string;
  color: string;
  marker_color: string | null;
  label: string;
  label_lon: number | null;
  label_lat: number | null;
  area_square_meters: number | null;
};
type FeatureGeometryFeature = GeoJSON.Feature<
  FeatureMapGeometry,
  FeatureGeometryProperties
>;
type FeatureGeometryCollection = GeoJSON.FeatureCollection<
  FeatureMapGeometry,
  FeatureGeometryProperties
>;

function isFeatureMapGeometry(value: unknown): value is FeatureMapGeometry {
  if (typeof value !== "object" || value === null) return false;
  const type = (value as { type?: unknown }).type;
  return (
    type === "LineString" ||
    type === "MultiLineString" ||
    type === "Polygon" ||
    type === "MultiPolygon"
  );
}

function hasRenderableGeometry(feature: ClusterFeatureInput): boolean {
  return (
    (feature.kind === "route" || feature.kind === "area") &&
    isFeatureMapGeometry(feature.geometry)
  );
}

type CoincidentEntry = {
  feature_id: string;
  name: string;
  kind: string;
  lon: number;
  lat: number;
  marker_color?: string | null;
};

const FEATURE_KIND_LABELS: Record<string, string> = {
  place: "장소",
  event: "행사",
  notice: "공지",
  price: "가격",
  route: "경로",
  area: "구역",
};

const FEATURE_KIND_FALLBACK_COLORS: Record<string, string> = {
  place: "#2563eb",
  event: "#db2777",
  notice: "#dc2626",
  price: "#16a34a",
  route: "#7c3aed",
  area: "#d97706",
};

function featureKindLabel(kind: string): string {
  return FEATURE_KIND_LABELS[kind] ?? kind;
}

function coincidentEntryColor(entry: CoincidentEntry): string {
  if (entry.marker_color) return resolveMarkerColor(entry.marker_color);
  return FEATURE_KIND_FALLBACK_COLORS[entry.kind] ?? "#64748b";
}

function coincidentEntriesFromPointFeatures(
  features: Array<GeoJSON.Feature<GeoJSON.Point, GeoJSON.GeoJsonProperties>>,
): CoincidentEntry[] {
  const entries: CoincidentEntry[] = [];
  for (const feature of features) {
    const properties = feature.properties ?? {};
    const featureId = properties.feature_id;
    if (featureId == null) continue;
    const [lon, lat] = feature.geometry.coordinates;
    entries.push({
      feature_id: String(featureId),
      name: String(properties.name ?? featureId),
      kind: String(properties.kind ?? ""),
      lon,
      lat,
      marker_color:
        typeof properties.marker_color === "string"
          ? properties.marker_color
          : null,
    });
  }
  entries.sort((a, b) =>
    a.kind === b.kind
      ? a.name.localeCompare(b.name, "ko")
      : a.kind.localeCompare(b.kind),
  );
  return entries;
}

/** 마커 우상단에 겹침 개수 배지를 단다(클릭하면 선택 팝업이 뜬다는 신호). */
function appendCountBadge(el: HTMLElement, count: number, color: string): void {
  if (!el.style.position) el.style.position = "relative";
  const badge = document.createElement("div");
  badge.textContent = String(count);
  badge.setAttribute("aria-hidden", "true");
  badge.style.position = "absolute";
  badge.style.top = "-6px";
  badge.style.right = "-6px";
  badge.style.minWidth = "16px";
  badge.style.height = "16px";
  badge.style.padding = "0 3px";
  badge.style.borderRadius = "8px";
  badge.style.background = color;
  badge.style.color = "#ffffff";
  badge.style.fontSize = "10px";
  badge.style.fontWeight = "700";
  badge.style.lineHeight = "16px";
  badge.style.textAlign = "center";
  badge.style.border = "1.5px solid #ffffff";
  badge.style.boxShadow = "0 1px 3px rgba(0,0,0,0.3)";
  badge.style.pointerEvents = "none";
  badge.style.boxSizing = "border-box";
  el.appendChild(badge);
}

function createFeatureMarkerElement({
  markerIcon,
  markerColor,
  transport,
  placeName,
  priceLabel,
  title,
  badgeCount,
  onClick,
}: {
  markerIcon?: string | null;
  markerColor?: string | null;
  transport: boolean;
  placeName?: string;
  priceLabel?: string | null;
  title: string;
  badgeCount?: number;
  onClick?: (event: MouseEvent) => void;
}): HTMLDivElement {
  const size = transport ? MAP_MARKERS.transportSize : MAP_MARKERS.placeSize;
  const iconSize = transport ? MAP_MARKERS.transportIconSize : MAP_MARKERS.placeIconSize;
  const icon = createMarkerElement({
    markerIcon,
    markerColor,
    size,
    title,
  });
  icon.style.boxSizing = "border-box";
  icon.style.fontSize = `${iconSize}px`;
  applyTokenMarkerColor(icon, markerColor);
  const markerLabel = priceLabel ?? null;
  if (!markerLabel) {
    if (onClick) bindSelection(icon, onClick);
    if (badgeCount && badgeCount > 1) {
      appendCountBadge(icon, badgeCount, markerColorValue(markerColor));
    } else if (placeName) {
      // 이름은 원 바깥에 두어 좌표 중심을 바꾸지 않는다. 같은 버튼으로 선택한다.
      const label = document.createElement("span");
      label.setAttribute("aria-hidden", "true");
      label.textContent = placeName;
      Object.assign(label.style, {
        position: "absolute", left: "calc(100% + 4px)", top: "50%", transform: "translateY(-50%)",
        width: "max-content", maxWidth: "10.5rem", overflow: "hidden", textOverflow: "ellipsis",
        whiteSpace: "nowrap", font: "600 12px/1.3 var(--font-sans)", color: "var(--text-primary)",
        textShadow: "0 0 2px var(--card), 0 0 4px var(--card), 0 0 6px var(--card)",
      });
      icon.appendChild(label);
    }
    return icon;
  }

  const color = markerColorValue(markerColor);
  // 아이콘이 좌표에 정확히 앵커링되도록 wrapper 박스를 아이콘 크기로 유지하고,
  // 라벨(가격)은 absolute로 아이콘 오른쪽에 띄운다. flex로 [icon][label]을 나열하면
  // maplibre 기본 center 앵커가 wrapper 중앙(=아이콘과 라벨 사이)을 좌표에 놓아, 아이콘이
  // 라벨 폭 절반만큼 왼쪽으로 어긋난다(price 마커가 좌표에서 어긋나 보이던 원인).
  const wrapper = document.createElement("div");
  wrapper.title = `${title} ${markerLabel.replace(/\n/g, " ")}`;
  wrapper.style.position = "absolute";
  wrapper.style.width = `${size}px`;
  wrapper.style.height = `${size}px`;
  wrapper.style.display = "flex";
  wrapper.style.alignItems = "center";
  wrapper.style.justifyContent = "center";
  wrapper.style.cursor = onClick ? "pointer" : "default";
  wrapper.style.userSelect = "none";

  const label = document.createElement("div");
  label.textContent = markerLabel;
  // 아이콘 오른쪽에 세로 중앙 정렬로 띄운다(레이아웃 흐름 밖 → wrapper 박스 크기에 영향 X).
  label.style.position = "absolute";
  label.style.left = "calc(100% + 4px)";
  label.style.top = "50%";
  label.style.transform = "translateY(-50%)";
  label.style.minWidth = priceLabel ? "58px" : "38px";
  label.style.padding = "3px 6px";
  label.style.borderRadius = "6px";
  label.style.background = "rgba(255,255,255,0.96)";
  label.style.border = `1px solid ${color}`;
  label.style.boxShadow = "0 1px 4px rgba(0,0,0,0.24)";
  label.style.color = "#111827";
  label.style.fontSize = "11px";
  label.style.fontWeight = "700";
  label.style.lineHeight = "1.18";
  label.style.whiteSpace = "pre";
  label.style.textAlign = "left";
  label.style.pointerEvents = "none";

  wrapper.append(icon, label);
  if (onClick) bindSelection(wrapper, onClick);
  if (badgeCount && badgeCount > 1) {
    appendCountBadge(wrapper, badgeCount, color);
  }
  return wrapper;
}

function areaLabel(areaSquareMeters: number | null | undefined): string | null {
  if (
    typeof areaSquareMeters !== "number" ||
    !Number.isFinite(areaSquareMeters)
  ) {
    return null;
  }
  if (areaSquareMeters >= 1_000_000) {
    return `${(areaSquareMeters / 1_000_000).toLocaleString("ko-KR", {
      maximumFractionDigits: 1,
    })} km2`;
  }
  return `${Math.round(areaSquareMeters).toLocaleString("ko-KR")} m2`;
}

function geometryLabel(feature: ClusterFeatureInput): string {
  if (feature.kind !== "area") return feature.name;
  const area = areaLabel(feature.area_square_meters);
  return area ? `${feature.name} - ${area}` : feature.name;
}

function geometryFeature(
  feature: ClusterFeatureInput,
  options: { selectedFeatureId: string | null; showAreaGeometry: boolean },
): FeatureGeometryFeature | null {
  if (
    (feature.kind !== "route" && feature.kind !== "area") ||
    !isFeatureMapGeometry(feature.geometry)
  ) {
    return null;
  }
  if (
    feature.kind === "area" &&
    !options.showAreaGeometry &&
    options.selectedFeatureId !== feature.feature_id
  ) {
    return null;
  }
  const markerColor = feature.marker_color ?? null;
  return {
    type: "Feature",
    geometry: feature.geometry,
    properties: {
      feature_id: feature.feature_id,
      name: feature.name,
      kind: feature.kind,
      category: feature.category ?? "",
      color: resolveMarkerColor(markerColor),
      marker_color: markerColor,
      label: geometryLabel(feature),
      label_lon: feature.lon,
      label_lat: feature.lat,
      area_square_meters: feature.area_square_meters ?? null,
    },
  };
}

function installGeometryLayerLifecycle(
  map: MapLibreMap,
  getGeometryData: () => FeatureGeometryCollection,
  onSelectFeature: (featureId: string) => void,
): () => void {
  const ensureGeometryLayers = () => {
    if (!map.getSource(GEOMETRY_SOURCE_ID)) {
      map.addSource(GEOMETRY_SOURCE_ID, {
        type: "geojson",
        data: getGeometryData(),
      });
    }
    if (!map.getLayer(AREA_FILL_LAYER_ID)) {
      map.addLayer({
        id: AREA_FILL_LAYER_ID,
        type: "fill",
        source: GEOMETRY_SOURCE_ID,
        filter: ["==", ["get", "kind"], "area"],
        paint: {
          "fill-color": ["get", "color"],
          "fill-opacity": 0.22,
        },
      });
    }
    if (!map.getLayer(AREA_OUTLINE_LAYER_ID)) {
      map.addLayer({
        id: AREA_OUTLINE_LAYER_ID,
        type: "line",
        source: GEOMETRY_SOURCE_ID,
        filter: ["==", ["get", "kind"], "area"],
        paint: {
          "line-color": ["get", "color"],
          "line-opacity": 0.9,
          "line-width": ["interpolate", ["linear"], ["zoom"], 8, 1.2, 14, 2.8],
        },
      });
    }
    if (!map.getLayer(ROUTE_LINE_LAYER_ID)) {
      map.addLayer({
        id: ROUTE_LINE_LAYER_ID,
        type: "line",
        source: GEOMETRY_SOURCE_ID,
        filter: ["==", ["get", "kind"], "route"],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": ["get", "color"],
          "line-opacity": 0.92,
          "line-width": ["interpolate", ["linear"], ["zoom"], 8, 2, 14, 4.5],
        },
      });
    }
  };
  const handleGeometryClick = (event: maplibregl.MapLayerMouseEvent) => {
    const featureId = event.features?.[0]?.properties?.feature_id;
    if (typeof featureId === "string") onSelectFeature(featureId);
  };
  const handleMouseEnter = () => {
    map.getCanvas().style.cursor = "pointer";
  };
  const handleMouseLeave = () => {
    map.getCanvas().style.cursor = "";
  };

  ensureGeometryLayers();
  for (const layerId of GEOMETRY_LAYER_IDS) {
    map.on("click", layerId, handleGeometryClick);
    map.on("mouseenter", layerId, handleMouseEnter);
    map.on("mouseleave", layerId, handleMouseLeave);
  }
  map.on("styledata", ensureGeometryLayers);

  return () => {
    map.off("styledata", ensureGeometryLayers);
    for (const layerId of GEOMETRY_LAYER_IDS) {
      map.off("click", layerId, handleGeometryClick);
      map.off("mouseenter", layerId, handleMouseEnter);
      map.off("mouseleave", layerId, handleMouseLeave);
    }
    map.getCanvas().style.cursor = "";
    try {
      for (const layerId of [...GEOMETRY_LAYER_IDS].reverse()) {
        if (map.getLayer(layerId)) map.removeLayer(layerId);
      }
      if (map.getSource(GEOMETRY_SOURCE_ID)) {
        map.removeSource(GEOMETRY_SOURCE_ID);
      }
    } catch {
      // 지도가 teardown 중일 수 있다.
    }
  };
}

function createGeometryLabelElement(
  feature: FeatureGeometryFeature,
  onSelectFeature: ((featureId: string) => void) | undefined,
): HTMLDivElement {
  const element = document.createElement("div");
  const color = feature.properties.color;
  element.dataset.featureId = feature.properties.feature_id;
  element.textContent = feature.properties.label;
  element.title = `${feature.properties.name} (${feature.properties.kind})`;
  element.style.maxWidth = "13rem";
  element.style.padding = "3px 7px";
  element.style.borderRadius = "6px";
  element.style.background = "rgba(255,255,255,0.92)";
  element.style.border = `1px solid ${color}`;
  element.style.boxShadow = "0 1px 4px rgba(0,0,0,0.22)";
  element.style.color = "#111827";
  element.style.fontSize = "11px";
  element.style.fontWeight = "600";
  element.style.lineHeight = "1.2";
  element.style.whiteSpace = "normal";
  element.style.textAlign = "center";
  element.style.pointerEvents = onSelectFeature ? "auto" : "none";
  element.style.cursor = onSelectFeature ? "pointer" : "default";
  element.style.userSelect = "none";
  if (onSelectFeature) {
    element.setAttribute("aria-label", element.title);
    bindSelection(element, () =>
      onSelectFeature(feature.properties.feature_id),
    );
  } else {
    element.setAttribute("role", "img");
    element.setAttribute("aria-label", element.title);
  }
  return element;
}

export interface ServerClusterInput {
  cluster_key: string;
  feature_count: number;
  lon: number;
  lat: number;
  singleton?: ClusterFeatureInput | null;
}

// 단일 마커도 같은 색인에 넣어 인접 지역과 겹치면 원래 건수로 합산한다.
function serverPoints(clusters: readonly ServerClusterInput[]) {
  const points = new Map<string, ClusterPoint>();
  const singletons = new Map<string, ClusterFeatureInput>();
  const featureIds = new Set<string>();
  for (const { cluster_key: id, lon, lat, feature_count: count, singleton } of clusters) {
    if (!id || points.has(id) || !Number.isFinite(lon) || !Number.isFinite(lat) ||
        !Number.isSafeInteger(count) || count <= 0) continue;
    if (count === 1 && typeof singleton?.feature_id === "string" && singleton.feature_id.trim()) {
      if (featureIds.has(singleton.feature_id)) continue;
      featureIds.add(singleton.feature_id);
      singletons.set(id, singleton);
    }
    points.set(id, { id, lngLat: [lon, lat], count });
  }
  return { points: [...points.values()], singletons };
}

// Map 분류 06은 교통이다. 서버 단일 마커와 개별 Feature에 같은 크기·이름·가격 규칙을 쓴다.
function markerPresentation(name: string, kind: string, category: string, priceLabel: string | null) {
  const title = `${name} (${kind})`;
  return {
    title,
    ariaLabel: priceLabel ? `${title} ${priceLabel.replace(/\n/g, " ")}` : title,
    transport: category.startsWith("06") || kind === "price" || Boolean(priceLabel),
    placeName: kind === "place" && !priceLabel ? name : undefined,
  };
}

function ServerFeatureMarker({ map, point, feature, selected, onSelect }: {
  map: MapLibreMap;
  point: ClusterPoint;
  feature: ClusterFeatureInput;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const marker = useRef<MapLibreMarker | null>(null);
  const { feature_id: id, marker_icon: markerIcon, marker_color: markerColor } = feature;
  const priceLabel = priceMarkerLabel(feature.price_summary);
  const { title, ariaLabel, transport, placeName } = markerPresentation(
    feature.name, feature.kind, feature.category ?? "", priceLabel,
  );

  useLayoutEffect(() => {
    const element = createFeatureMarkerElement({
      title, markerIcon, markerColor, transport, placeName, priceLabel,
    });
    element.dataset.featureId = id;
    element.setAttribute("aria-label", ariaLabel);
    marker.current = new maplibregl.Marker({ element });
    return () => {
      marker.current?.remove();
      marker.current = null;
    };
  }, [map, id, title, markerIcon, markerColor, transport, placeName, priceLabel, ariaLabel]);

  useLayoutEffect(() => {
    const instance = marker.current;
    if (!instance) return;
    instance.setLngLat(point.lngLat);
    const element = instance.getElement();
    if (!element.isConnected) instance.addTo(map);
    setSelectedOutline(element, selected);
    return bindSelection(element, () => onSelect(id));
  });
  return null;
}

function ServerBubble({ map, center, members, expansion }: {
  map: MapLibreMap;
  center: [number, number];
  members: readonly { properties: ClusterPoint }[];
  expansion?: number;
}) {
  const marker = useRef<MapLibreMarker | null>(null);
  const [lon, lat] = center;
  const keys = members.map(({ properties }) => String(properties.id));
  const membership = JSON.stringify(keys);
  const single = keys.length === 1 ? keys[0] : undefined;
  const count = sumClusterCounts(members, ({ properties }) => properties.count);

  // React가 지역·병합 키로 재사용하는 마커는 위치와 표시값만 갱신해 초점을 보존한다.
  useLayoutEffect(() => () => {
    marker.current?.remove();
    marker.current = null;
  }, [map]);

  useLayoutEffect(() => {
    if (count === null) {
      marker.current?.remove();
      marker.current = null;
      return;
    }
    if (!marker.current) {
      marker.current = new maplibregl.Marker({ element: createClusterElement(count), anchor: "center" })
        .setLngLat([lon, lat]).addTo(map);
    } else {
      marker.current.setLngLat([lon, lat]);
    }
    const element = marker.current.getElement();
    setClusterCount(element, count);
    element.dataset.clusterKeys = membership;
    if (single) element.dataset.clusterKey = single;
    else delete element.dataset.clusterKey;
    return bindSelection(element, () => zoomIntoCluster(map, element, [lon, lat], expansion));
  }, [map, lon, lat, count, membership, single, expansion]);
  return null;
}

export function VWorldServerClusters({ clusters, selectedFeatureId, onSelectFeature }: {
  clusters: readonly ServerClusterInput[];
  selectedFeatureId?: string | null;
  onSelectFeature?: (id: string) => void;
}) {
  const map = useMap();
  // 관리자 API가 줌 13까지 지역 집계를 보내므로 서버 버블만 그 경계까지 겹침을 막는다.
  const { points, singletons } = useMemo(() => serverPoints(clusters), [clusters]);
  if (!map || !points.length) return null;
  return (
    <ClusterLayer
      points={points}
      radius={MAP_MARKERS.clusterRadius}
      maxZoom={FEATURE_CLUSTER_MAX_ZOOM}
      renderMarker={point => {
        const feature = singletons.get(String(point.id));
        return feature && onSelectFeature ? (
          <ServerFeatureMarker
            map={map}
            point={point}
            feature={feature}
            selected={selectedFeatureId === feature.feature_id}
            onSelect={onSelectFeature}
          />
        ) : (
          <ServerBubble map={map} center={point.lngLat} members={[{ properties: point }]} />
        );
      }}
      renderCluster={(group, _regions, index) => {
        const id = group.properties.cluster_id;
        if (id == null) return null;
        return (
          <ServerBubble
            map={map}
            center={group.geometry.coordinates}
            members={index.getLeaves(id, Infinity)}
            expansion={index.getClusterExpansionZoom(id)}
          />
        );
      }}
    />
  );
}

/**
 * maplibre 네이티브 클러스터링(GeoJSON source `cluster:true`)으로 feature 점을
 * 그루핑하고, 클러스터(원+카운트)·개별(category 아이콘)을 **DOM 마커**로 렌더한다
 * (maplibre 공식 "Display HTML clusters" 패턴). VWorld style에 sprite/glyphs가
 * 없어 GL symbol/text 레이어 대신 DOM을 쓴다. 뷰포트에 보이는 마커만 풀에서
 * 재사용하므로 개별 마커 수백 개를 매 패닝마다 teardown/recreate하던 churn이 없다.
 */
export function VWorldFeatureClusters({
  features,
  onSelectFeature,
  selectedFeatureId = null,
  showAreaGeometry = true,
  clusterRadius = MAP_MARKERS.clusterRadius,
  clusterMaxZoom = MAP_MARKERS.clusterMaxZoom,
}: {
  features: ReadonlyArray<ClusterFeatureInput>;
  onSelectFeature?: (featureId: string) => void;
  selectedFeatureId?: string | null;
  showAreaGeometry?: boolean;
  clusterRadius?: number;
  clusterMaxZoom?: number;
}) {
  const map = useMap();
  const onSelectRef = useRef(onSelectFeature);
  const selectionGenerationRef = useRef(0);
  const selectedFeatureIdRef = useRef<string | null>(selectedFeatureId);
  const priceSummariesRef = useRef(
    new Map<string, readonly ClusterPriceSummaryPoint[]>(),
  );
  // 현재 화면에 떠 있는 point/label 마커 element를 feature_id로 추적해, selection 변경
  // 시 마커 풀을 건드리지 않고 outline만 토글한다(#500 (c)).
  const pointElementsRef = useRef(new Map<string, HTMLElement>());
  const labelElementsRef = useRef(new Map<string, HTMLElement>());
  const schedulePointMarkerUpdateRef = useRef<(() => void) | null>(null);
  // 같은 feature_id가 중복 유입돼도(tile 경계 중복, keepPreviousData 전환 등) 마커/
  // 도형이 겹쳐 중복으로 보이지 않도록 렌더 입력을 feature_id로 dedup한다(첫 항목
  // 유지). Feature/Curated 지도 공통 방어선. 중복이 없으면 원본 배열을 그대로 반환해
  // 불필요한 재렌더를 피한다.
  const dedupedFeatures = useMemo(() => {
    const byId = new Map<string, ClusterFeatureInput>();
    for (const f of features) {
      if (!byId.has(f.feature_id)) byId.set(f.feature_id, f);
    }
    return byId.size === features.length ? features : Array.from(byId.values());
  }, [features]);
  const hasPriceSummary = useMemo(
    () =>
      dedupedFeatures.some(
        (feature) => (feature.price_summary?.length ?? 0) > 0,
      ),
    [dedupedFeatures],
  );

  useLayoutEffect(() => {
    onSelectRef.current = onSelectFeature && (featureId => {
      selectionGenerationRef.current += 1;
      onSelectFeature(featureId);
    });
    selectedFeatureIdRef.current = selectedFeatureId;
    const summaries = new Map<string, readonly ClusterPriceSummaryPoint[]>();
    for (const feature of dedupedFeatures) {
      if (feature.price_summary && feature.price_summary.length > 0) {
        summaries.set(feature.feature_id, feature.price_summary);
      }
    }
    priceSummariesRef.current = summaries;
  });

  // 페이지를 자정 너머 열어 둔 경우에도 price marker의 날짜 표기가 바뀌도록 KST
  // 자정에만 DOM 마커 갱신을 예약한다. 분 단위 state tick/re-render는 만들지 않는다.
  useEffect(() => {
    if (!hasPriceSummary) return;
    return scheduleKstMidnightTicks(() => {
      schedulePointMarkerUpdateRef.current?.();
    });
  }, [hasPriceSummary]);

  // 도형 라벨이 이미 있는 구역에는 중심점을 겹쳐 그리지 않는다.
  // 일반 장소 선택만으로는 점 색인을 다시 만들지 않는다.
  const selectedAreaId = !showAreaGeometry && selectedFeatureId && dedupedFeatures.some(
    item => item.feature_id === selectedFeatureId && item.kind === "area" && hasRenderableGeometry(item),
  ) ? selectedFeatureId : null;
  const data = useMemo<GeoJSON.FeatureCollection<GeoJSON.Point>>(
    () => ({
      type: "FeatureCollection",
      features: dedupedFeatures.flatMap((f) =>
        typeof f.lon === "number" &&
        typeof f.lat === "number" &&
        (!hasRenderableGeometry(f) ||
          (f.kind === "area" && !showAreaGeometry && selectedAreaId !== f.feature_id))
          ? [
              {
                type: "Feature" as const,
                geometry: {
                  type: "Point" as const,
                  coordinates: [f.lon, f.lat],
                },
                properties: {
                  feature_id: f.feature_id,
                  name: f.name,
                  kind: f.kind,
                  category: f.category ?? "",
                  marker_icon: f.marker_icon ?? null,
                  marker_color: f.marker_color ?? null,
                },
              },
            ]
          : [],
      ),
    }),
    [dedupedFeatures, selectedAreaId, showAreaGeometry],
  );
  // 선택이나 데이터가 교체돼도 지도에서 같은 마커와 좌표를 재사용할 수 있다.
  useLayoutEffect(() => {
    selectionGenerationRef.current += 1;
  }, [map, data, selectedFeatureId]);

  const clusterSourceConfigRef = useRef({
    data,
    clusterRadius,
    clusterMaxZoom,
  });
  useLayoutEffect(() => {
    clusterSourceConfigRef.current = {
      data,
      clusterRadius,
      clusterMaxZoom,
    };
  }, [data, clusterRadius, clusterMaxZoom]);
  const geometryData = useMemo<FeatureGeometryCollection>(
    () => ({
      type: "FeatureCollection",
      features: dedupedFeatures.flatMap((feature) => {
        const item = geometryFeature(feature, {
          selectedFeatureId,
          showAreaGeometry,
        });
        return item ? [item] : [];
      }),
    }),
    [dedupedFeatures, selectedFeatureId, showAreaGeometry],
  );
  const geometryDataRef = useRef(geometryData);

  // 예약된 프레임이 새 데이터와 이전 타일을 함께 읽지 않도록 페인트 전에 교체한다.
  useLayoutEffect(() => {
    if (map === null) return;
    const source = map.getSource(CLUSTER_SOURCE_ID) as
      | maplibregl.GeoJSONSource
      | undefined;
    source?.setData(data);
    schedulePointMarkerUpdateRef.current?.();
  }, [map, data]);

  useEffect(() => {
    if (map === null) return;
    geometryDataRef.current = geometryData;
    const source = map.getSource(GEOMETRY_SOURCE_ID) as
      | maplibregl.GeoJSONSource
      | undefined;
    source?.setData(geometryData);
  }, [map, geometryData]);

  useEffect(() => {
    if (map === null) return;
    return installGeometryLayerLifecycle(
      map,
      () => geometryDataRef.current,
      (featureId) => onSelectRef.current?.(featureId),
    );
  }, [map]);

  // geometry LABEL 마커를 feature_id로 풀링한다(#500 (d)). geometryData가 바뀌어도
  // 전체 teardown/recreate 대신 setLngLat로 위치만 갱신하고, 사라진 feature만 remove한다.
  const labelMarkersRef = useRef(new Map<string, MapLibreMarker>());
  useEffect(() => {
    if (map === null) return;
    const pool = labelMarkersRef.current;
    const elements = labelElementsRef.current;
    const next = new Set<string>();

    for (const feature of geometryData.features) {
      const lon = feature.properties.label_lon;
      const lat = feature.properties.label_lat;
      if (typeof lon !== "number" || typeof lat !== "number") continue;
      const id = feature.properties.feature_id;
      next.add(id);
      let marker = pool.get(id);
      if (marker === undefined) {
        const element = createGeometryLabelElement(
          feature,
          onSelectRef.current,
        );
        marker = new maplibregl.Marker({ anchor: "center", element })
          .setLngLat([lon, lat])
          .addTo(map);
        pool.set(id, marker);
        elements.set(id, element);
      } else {
        marker.setLngLat([lon, lat]);
      }
      setSelectedOutline(
        elements.get(id) ?? (marker.getElement() as HTMLElement),
        selectedFeatureIdRef.current === id,
      );
    }

    for (const [id, marker] of pool) {
      if (!next.has(id)) {
        marker.remove();
        pool.delete(id);
        elements.delete(id);
      }
    }
  }, [map, geometryData]);

  // map teardown 시 label 마커 풀 정리.
  useEffect(() => {
    if (map === null) return;
    const pool = labelMarkersRef.current;
    const elements = labelElementsRef.current;
    return () => {
      for (const marker of pool.values()) marker.remove();
      pool.clear();
      elements.clear();
    };
  }, [map]);

  const picker = useFeaturePointMarkers({
    map, clusterSourceConfigRef, pointElementsRef, labelElementsRef, selectedFeatureIdRef,
    priceSummariesRef, onSelectRef, selectionGenerationRef, schedulePointMarkerUpdateRef,
  });

  // 필터 교체 시 이전 목록의 버튼이 남지 않도록 지도 데이터를 갱신하기 전에 닫는다.
  // 목록을 새로 열거나 같은 데이터로 다시 렌더링할 때는 유지한다.
  const closePreviousPicker = useEffectEvent(() => picker?.popup.remove());
  useLayoutEffect(() => {
    closePreviousPicker();
  }, [map, data]);

  // 선택 변경 시 마커 풀/레이어를 건드리지 않고, 현재 떠 있는 point/label element의
  // outline만 다시 칠한다(#500 (c)). render마다 가벼우므로 deps에 selectedFeatureId만 둔다.
  useEffect(() => {
    for (const [featureId, element] of pointElementsRef.current) {
      setSelectedOutline(element, selectedFeatureId === featureId);
    }
    for (const [featureId, element] of labelElementsRef.current) {
      setSelectedOutline(element, selectedFeatureId === featureId);
    }
  }, [selectedFeatureId]);

  return picker && picker.map === map
    ? <FeaturePickerPortal picker={picker} onSelectFeature={onSelectFeature} />
    : null;
}

// 지도 인스턴스가 바뀔 때만 점 마커 풀을 교체한다. 데이터와 선택은 기존 참조를 통해 갱신한다.
function useFeaturePointMarkers({
  map, clusterSourceConfigRef, pointElementsRef, labelElementsRef, selectedFeatureIdRef,
  priceSummariesRef, onSelectRef, selectionGenerationRef, schedulePointMarkerUpdateRef,
}: {
  map: MapLibreMap | null;
  clusterSourceConfigRef: React.RefObject<{
    data: GeoJSON.FeatureCollection<GeoJSON.Point>;
    clusterRadius: number;
    clusterMaxZoom: number;
  }>;
  pointElementsRef: React.RefObject<Map<string, HTMLElement>>;
  labelElementsRef: React.RefObject<Map<string, HTMLElement>>;
  selectedFeatureIdRef: React.RefObject<string | null>;
  priceSummariesRef: React.RefObject<Map<string, readonly ClusterPriceSummaryPoint[]>>;
  onSelectRef: React.RefObject<((featureId: string) => void) | undefined>;
  selectionGenerationRef: React.RefObject<number>;
  schedulePointMarkerUpdateRef: React.RefObject<(() => void) | null>;
}) {
  const [picker, setPicker] = useState<FeaturePicker | null>(null);

  // source/layer + 마커 풀 생애주기 (map 1회).
  useEffect(() => {
    if (map === null) return;
    const SRC = CLUSTER_SOURCE_ID;
    const markers = new Map<string, MapLibreMarker>();
    // DOM 마커가 잠시 남아도 현재 데이터로 완성한 프레임의 요소와 그룹만 선택한다.
    let frame: {
      source: maplibregl.GeoJSONSource;
      data: GeoJSON.FeatureCollection<GeoJSON.Point>;
      groups: Map<string, CoincidentEntry[]>;
    } | null = null;
    const currentFrame = () =>
      frame && frame.data === clusterSourceConfigRef.current.data && frame.source === map.getSource(SRC)
        ? frame : null;
    const currentMarkerFrame = (id: string, element: HTMLElement) =>
      element.isConnected && markers.get(id)?.getElement() === element ? currentFrame() : null;
    let onScreen = new Set<string>();
    // ref.current를 effect 시작 시 한 번 캡처해 cleanup에서도 같은 Map을 쓴다
    // (react-hooks/exhaustive-deps: cleanup에서 ref.current 직접 읽기 경고 회피).
    const pointElements = pointElementsRef.current;
    let raf = 0;

    const ensureSource = () => {
      if (map.getSource(SRC)) return;
      const initial = clusterSourceConfigRef.current;
      map.addSource(SRC, {
        type: "geojson",
        data: initial.data,
        cluster: true,
        clusterRadius: initial.clusterRadius,
        clusterMaxZoom: initial.clusterMaxZoom,
      });
      // querySourceFeatures가 렌더된 feature를 돌려주도록 투명 circle 레이어를 둔다.
      map.addLayer({
        id: `${SRC}-clusters`,
        type: "circle",
        source: SRC,
        filter: ["has", "point_count"],
        paint: { "circle-radius": 1, "circle-opacity": 0 },
      });
      map.addLayer({
        id: `${SRC}-points`,
        type: "circle",
        source: SRC,
        filter: ["!", ["has", "point_count"]],
        paint: { "circle-radius": 1, "circle-opacity": 0 },
      });
    };

    const { showCoincidentPopup, showClusterSelectionPopup, closePopup } = createFeaturePicker(
      map, setPicker, featureId => onSelectRef.current?.(featureId),
      () => { selectionGenerationRef.current += 1; },
      currentFrame,
    );

    const updateMarkers = () => {
      const source = map.getSource<maplibregl.GeoJSONSource>(SRC);
      if (!source || !map.isStyleLoaded() || !map.isSourceLoaded(SRC)) return;
      const data = clusterSourceConfigRef.current.data;
      const next = new Set<string>();
      const selectedId = selectedFeatureIdRef.current;
      pointElements.clear();
      const rendered = map.querySourceFeatures(SRC);
      // GeoJSON source는 tile 경계에서 같은 feature/cluster를 중복 반환할 수 있다.
      // 겹침 계산 전에 먼저 dedup해 badge count와 두 번의 전체 순회 비용이 부풀지 않게 한다.
      const uniqueRendered: typeof rendered = [];
      const renderedIds = new Set<string>();
      for (const feat of rendered) {
        const props = feat.properties ?? {};
        let identity: string | null = null;
        if (props.cluster && props.cluster_id != null) {
          identity = `cluster-${String(props.cluster_id)}`;
        } else if (!props.cluster && props.feature_id != null) {
          // 도형으로 전환한 직후에는 이전 타일에 남은 중심점을 다시 올리지 않는다.
          if (labelElementsRef.current.has(String(props.feature_id))) continue;
          identity = `pt-${String(props.feature_id)}`;
        }
        if (identity === null || renderedIds.has(identity)) continue;
        renderedIds.add(identity);
        uniqueRendered.push(feat);
      }
      // 겹침 그룹 선계산: 화면 픽셀 셀(≈마커 크기)로 point feature를 묶는다. zoom마다
      // 픽셀 위치가 바뀌므로 갱신할 때마다 다시 계산하고, 클릭 시 완성된 프레임에서 읽는다.
      const OVERLAP_PX = MAP_MARKERS.transportSize;
      const cellGroups = new Map<string, CoincidentEntry[]>();
      for (const feat of uniqueRendered) {
        if (feat.geometry.type !== "Point") continue;
        const props = feat.properties ?? {};
        if (props.cluster) continue;
        const c = feat.geometry.coordinates as [number, number];
        const p = map.project(c);
        const cellKey = `${Math.round(p.x / OVERLAP_PX)}:${Math.round(p.y / OVERLAP_PX)}`;
        const entry: CoincidentEntry = {
          feature_id: String(props.feature_id),
          name: String(props.name),
          kind: String(props.kind),
          lon: c[0],
          lat: c[1],
          marker_color:
            typeof props.marker_color === "string" ? props.marker_color : null,
        };
        const arr = cellGroups.get(cellKey);
        if (arr) arr.push(entry);
        else cellGroups.set(cellKey, [entry]);
      }
      const coincident = new Map<string, CoincidentEntry[]>();
      for (const arr of cellGroups.values()) {
        if (arr.length > 1) {
          arr.sort((a, b) =>
            a.kind === b.kind
              ? a.name.localeCompare(b.name, "ko")
              : a.kind.localeCompare(b.kind),
          );
        }
        for (const e of arr) coincident.set(e.feature_id, arr);
      }
      for (const feat of uniqueRendered) {
        if (feat.geometry.type !== "Point") continue;
        const coords = feat.geometry.coordinates as [number, number];
        const props = feat.properties ?? {};
        if (props.cluster) {
          const id = `cluster-${String(props.cluster_id)}`;
          const count = Number(props.point_count) || 0;
          const clusterId = props.cluster_id as number;
          let marker = markers.get(id);
          if (marker === undefined) {
            const element = createClusterElement(count);
            element.dataset.clusterId = String(clusterId);
            // 클릭 핸들러는 element.dataset에서 *현재* clusterId/coords를 읽어
            // 캐시 HIT 재사용 시 stale closure로 옛 클러스터를 확대하지 않게 한다.
            element.dataset.lon = String(coords[0]);
            element.dataset.lat = String(coords[1]);
            element.dataset.pointCount = String(count);
            bindSelection(element, () => {
              const current = currentMarkerFrame(id, element);
              if (!current) return;
              // 확대와 목록 조회가 같은 선택에 속할 때만 결과를 반영한다.
              const generation = ++selectionGenerationRef.current;
              const { source } = current;
              const currentClusterId = Number(element.dataset.clusterId);
              const currentPointCount = Number(element.dataset.pointCount) || 0;
              const currentCoords: [number, number] = [
                Number(element.dataset.lon),
                Number(element.dataset.lat),
              ];
              const stillCurrent = () =>
                generation === selectionGenerationRef.current &&
                currentMarkerFrame(id, element)?.source === source &&
                Number(element.dataset.lon) === currentCoords[0] &&
                Number(element.dataset.lat) === currentCoords[1];
              const openSelection = () => {
                if (!stillCurrent()) return;
                showClusterSelectionPopup(
                  source,
                  currentClusterId,
                  currentCoords,
                  currentPointCount,
                  element,
                  stillCurrent,
                );
              };
              void source
                .getClusterExpansionZoom(currentClusterId)
                .then((zoom) => {
                  if (!stillCurrent()) return;
                  if (!Number.isFinite(zoom) || !zoomIntoCluster(map, element, currentCoords, zoom)) {
                    openSelection();
                  }
                })
                .catch(openSelection);
            });
            marker = new maplibregl.Marker({ element }).setLngLat(coords);
            markers.set(id, marker);
          } else {
            // 캐시 HIT — 풀 마커를 *실제로* 갱신한다(#500 (a)): 위치 + count/label +
            // dataset(클릭 핸들러가 읽는 현재 id/coords).
            marker.setLngLat(coords);
            const element = marker.getElement();
            element.dataset.clusterId = String(clusterId);
            element.dataset.lon = String(coords[0]);
            element.dataset.lat = String(coords[1]);
            element.dataset.pointCount = String(count);
            setClusterCount(element, count);
          }
          next.add(id);
          if (!onScreen.has(id)) marker.addTo(map);
        } else {
          const featureId = String(props.feature_id);
          const id = `pt-${featureId}`;
          const markerIcon = (props.marker_icon as string | null) ?? undefined;
          const markerColor =
            (props.marker_color as string | null) ?? undefined;
          const priceLabel = priceMarkerLabel(
            priceSummariesRef.current.get(featureId),
          );
          const coincidentGroup = coincident.get(featureId);
          const coincidentCount = coincidentGroup ? coincidentGroup.length : 1;
          const { title, ariaLabel, transport, placeName } = markerPresentation(
            String(props.name), String(props.kind), String(props.category), priceLabel,
          );
          const renderKey = JSON.stringify({
            transport,
            placeName,
            markerIcon,
            markerColor,
            priceLabel,
            coincidentCount,
          });
          let marker = markers.get(id);
          const wasOnScreen = onScreen.has(id);
          if (
            marker === undefined ||
            marker.getElement().dataset.renderKey !== renderKey
          ) {
            marker?.remove();
            const element = createFeatureMarkerElement({
              transport,
              placeName,
              markerIcon,
              markerColor,
              priceLabel,
              title,
              badgeCount: coincidentCount,
              onClick: () => {
                const grp = currentMarkerFrame(id, element)?.groups.get(featureId);
                if (!grp) return;
                if (grp.length > 1) {
                  selectionGenerationRef.current += 1;
                  showCoincidentPopup(grp, element);
                } else onSelectRef.current?.(featureId);
              },
            });
            element.dataset.renderKey = renderKey;
            element.setAttribute("role", "button");
            element.setAttribute("aria-label", ariaLabel);
            marker = new maplibregl.Marker({ element }).setLngLat(coords);
            markers.set(id, marker);
            if (wasOnScreen) marker.addTo(map);
          } else {
            // 캐시 HIT — 위치 갱신 + name/kind 변경 시 title/aria refresh(#500 (a)).
            marker.setLngLat(coords);
            const element = marker.getElement();
            if (element.getAttribute("aria-label") !== ariaLabel) {
              element.title = ariaLabel;
              element.setAttribute("aria-label", ariaLabel);
            }
          }
          // selection outline은 마커 풀을 건드리지 않고 element에만 토글(#500 (c)).
          const element = marker.getElement();
          element.dataset.featureId = featureId;
          pointElements.set(featureId, element);
          setSelectedOutline(element, selectedId === featureId);
          next.add(id);
          if (!wasOnScreen) marker.addTo(map);
        }
      }
      for (const id of onScreen) {
        if (!next.has(id)) {
          markers.get(id)?.remove();
          markers.delete(id);
        }
      }
      onScreen = next;
      frame = { source, data, groups: coincident };
    };

    const scheduleUpdate = () => {
      if (raf !== 0) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        updateMarkers();
      });
    };

    const handleStyleData = () => {
      ensureSource();
    };

    const handleSourceData = (event: maplibregl.MapSourceDataEvent) => {
      // VWorld raster tile을 포함한 모든 source의 sourcedata가 발생한다. 자체 GeoJSON
      // source가 완전히 갱신된 시점만 받아 수백 DOM marker의 반복 순회를 막는다.
      if (event.sourceId !== SRC || !event.isSourceLoaded) return;
      scheduleUpdate();
    };

    ensureSource();
    schedulePointMarkerUpdateRef.current = scheduleUpdate;
    map.on("moveend", scheduleUpdate);
    map.on("sourcedata", handleSourceData);
    // setData 직후의 sourcedata에서는 isSourceLoaded=true여도 worker tile 교체가 아직
    // querySourceFeatures에 보이지 않을 수 있다. 이때 첫 rAF 조회가 비면 이후 마커가
    // 영구히 0개로 남으므로, map이 실제 idle에 도달한 시점에 한 번 더 동기화한다.
    // move/source 이벤트마다 순회하던 과거 방식과 달리 idle만 fallback으로 둔다.
    map.on("idle", scheduleUpdate);
    map.on("styledata", handleStyleData);
    scheduleUpdate();

    return () => {
      if (schedulePointMarkerUpdateRef.current === scheduleUpdate) {
        schedulePointMarkerUpdateRef.current = null;
      }
      frame = null;
      if (raf !== 0) cancelAnimationFrame(raf);
      map.off("moveend", scheduleUpdate);
      map.off("sourcedata", handleSourceData);
      map.off("idle", scheduleUpdate);
      map.off("styledata", handleStyleData);
      closePopup();
      for (const marker of markers.values()) marker.remove();
      markers.clear();
      pointElements.clear();
      onScreen = new Set();
      try {
        if (map.getLayer(`${SRC}-clusters`)) map.removeLayer(`${SRC}-clusters`);
        if (map.getLayer(`${SRC}-points`)) map.removeLayer(`${SRC}-points`);
        if (map.getSource(SRC)) map.removeSource(SRC);
      } catch {
        // 지도가 teardown 중일 수 있다.
      }
    };
  }, [
    map, clusterSourceConfigRef, pointElementsRef, labelElementsRef, selectedFeatureIdRef,
    priceSummariesRef, onSelectRef, selectionGenerationRef, schedulePointMarkerUpdateRef,
  ]);

  return picker;
}

type FeaturePicker = {
  isCurrent: () => boolean;
  map: MapLibreMap;
  popup: MapLibrePopup;
  container: HTMLDivElement;
  group: CoincidentEntry[];
  opener: HTMLElement;
};

// 지도마다 팝업을 하나만 유지하고 늦게 도착한 결과는 현재 마커에서만 연다.
function createFeaturePicker(
  map: MapLibreMap,
  setPicker: React.Dispatch<React.SetStateAction<FeaturePicker | null>>,
  onSelect: (featureId: string) => void,
  invalidateSelection: () => void,
  currentFrame: () => { source: maplibregl.GeoJSONSource; data: GeoJSON.FeatureCollection } | null,
) {
  // 겹친 좌표의 feature들을 나열해 선택하게 하는 팝업. 동일 좌표(같은 지점의
  // 여러 feature처럼)나 근접해 마커가 겹치는 경우, 마커 클릭이 이 팝업으로 분기한다.
  let activePopup: MapLibrePopup | null = null;
  const showCoincidentPopup = (
    group: CoincidentEntry[],
    opener: HTMLElement,
    lngLat: [number, number] = [group[0].lon, group[0].lat],
  ) => {
    const frame = currentFrame();
    if (!frame) return;
    const { source, data } = frame;
    activePopup?.remove();
    const container = document.createElement("div");
    container.style.width = "min(16rem, calc(100vw - 4rem))";
    const popup = new maplibregl.Popup({
      className: "map-overlap-popup",
      closeButton: true,
      closeOnClick: false,
      maxWidth: "min(18rem, calc(100vw - 2rem))",
    }).setLngLat(lngLat).setDOMContent(container);
    activePopup = popup;
    popup.once("close", () => {
      if (activePopup === popup) {
        activePopup = null;
        invalidateSelection();
      }
      setPicker(current => current?.popup === popup ? null : current);
    });
    // 포털을 붙이거나 행을 선택하기 직전에 지도와 원본이 그대로인지 다시 확인한다.
    const isCurrent = () => {
      const current = currentFrame();
      return activePopup === popup && current?.source === source && current.data === data;
    };
    setPicker({ map, popup, container, group, opener, isCurrent });
  };

  const showClusterSelectionPopup = (
    source: maplibregl.GeoJSONSource,
    clusterId: number,
    lngLat: [number, number],
    pointCount: number,
    opener: HTMLElement,
    stillCurrent: () => boolean,
  ) => {
    const limit = Math.max(1, Math.min(pointCount, 100));
    void source
      .getClusterLeaves(clusterId, limit, 0)
      .then((leaves) => {
        if (!stillCurrent()) return;
        const group = coincidentEntriesFromPointFeatures(
          leaves as Array<
            GeoJSON.Feature<GeoJSON.Point, GeoJSON.GeoJsonProperties>
          >,
        );
        if (group.length === 1) {
          onSelect(group[0].feature_id);
          return;
        }
        if (group.length > 1) showCoincidentPopup(group, opener, lngLat);
      })
      .catch(() => {
        /* 클러스터가 사라졌으면 무시 */
      });
  };

  return { showCoincidentPopup, showClusterSelectionPopup, closePopup: () => activePopup?.remove() };
}

function FeaturePickerPortal({ picker, onSelectFeature }: {
  picker: FeaturePicker;
  onSelectFeature?: (featureId: string) => void;
}) {
  // 첫 버튼에 초점을 주고 위치를 계산할 때 포털의 내용이 이미 있어야 한다.
  useLayoutEffect(() => {
    if (picker.isCurrent() && !picker.popup.isOpen()) picker.popup.addTo(picker.map);
  }, [picker]);

  return createPortal(
    <MapOverlapPicker
      items={picker.group}
      itemKey={item => item.feature_id}
      opener={picker.opener}
      popupRoot={node => node.closest(".maplibregl-popup")}
      onDismiss={() => picker.popup.remove()}
      onSelect={item => {
        if (picker.isCurrent()) onSelectFeature?.(item.feature_id);
        picker.popup.remove();
      }}
      renderItem={item => (
        <>
          <span aria-hidden="true" className="size-2.5 shrink-0 rounded-full"
            style={{ backgroundColor: coincidentEntryColor(item) }} />
          <span className="shrink-0 rounded-full bg-surface-muted px-1.5 py-1 text-2xs font-semibold">
            {featureKindLabel(item.kind)}
          </span>{" "}
          <span className="min-w-0 font-medium" ref={node => {
            // 지도 선택·검증은 같은 이름의 장소도 버튼의 feature_id로 구별한다.
            const button = node?.closest("button");
            if (button) button.dataset.featureId = item.feature_id;
          }}>{item.name}</span>
        </>
      )}
    />,
    picker.container,
  );
}
