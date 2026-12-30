// @vitest-environment jsdom
// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { MapStore, MapStoreContext } from "vworld-map-web";

import { ClusterZoomStatus, VWorldFeatureClusters, VWorldServerClusters, type ClusterFeatureInput, type ServerClusterInput } from "./vworld-map-view";

// WebGL과 지도 이동만 대역으로 두고 화면 병합은 설치된 VWorld ClusterLayer를 거친다.
vi.mock("maplibre-gl", async importOriginal => ({
  ...(await importOriginal<typeof import("maplibre-gl")>()),
  Popup: class {
    private root = document.createElement("div");
    private close?: () => void;
    setLngLat() { return this; }
    setDOMContent(node: HTMLElement) {
      this.root.className = "maplibregl-popup";
      this.root.append(node);
      return this;
    }
    once(_type: string, close: () => void) { this.close = close; return this; }
    isOpen() { return this.root.isConnected; }
    addTo() {
      document.body.append(this.root);
      this.root.querySelector("button")?.focus();
      return this;
    }
    remove() { this.root.remove(); this.close?.(); }
  },
  Marker: class {
    constructor(private options: { element: HTMLElement }) {}
    getElement() { return this.options.element; }
    setLngLat([lon, lat]: number[]) {
      this.getElement().dataset.center = JSON.stringify([lon, lat]);
      return this;
    }
    addTo() {
      document.body.appendChild(this.getElement());
      return this;
    }
    remove() { this.getElement().remove(); }
  },
}));

afterEach(cleanup);

function fixture(zoom: number) {
  const store = new MapStore();
  const sources = new Map<string, { data: GeoJSON.FeatureCollection }>();
  const canvas = render(<canvas tabIndex={0} />).container.querySelector("canvas")!;
  const events = new EventTarget();
  type EaseTo = (options: { center: [number, number]; zoom: number }) => Element | null;
  const easeTo = vi.fn<EaseTo>(() => document.activeElement);
  const getClusterExpansionZoom = vi.fn().mockResolvedValue(16);
  const getClusterLeaves = vi.fn();
  const map = {
    on: (name: string, listener: EventListener | string) => {
      if (typeof listener === "function") events.addEventListener(name, listener);
    },
    off: (name: string, listener: EventListener | string) => {
      if (typeof listener === "function") events.removeEventListener(name, listener);
    },
    easeTo,
    getZoom: () => zoom, getMaxZoom: () => 22,
    getBounds: () => ({
      getWest: () => 126, getEast: () => 128, getSouth: () => 36, getNorth: () => 38,
    }),
    isStyleLoaded: () => true,
    isSourceLoaded: vi.fn(() => true),
    addSource: (id: string, source: { data: GeoJSON.FeatureCollection }) =>
      sources.set(id, Object.assign(source, {
        getClusterExpansionZoom,
        getClusterLeaves,
        setData: (data: GeoJSON.FeatureCollection) => { source.data = data; },
      })),
    getSource: (id: string) => sources.get(id),
    removeSource: (id: string) => sources.delete(id),
    getCanvas: () => canvas,
    getLayer: vi.fn(), addLayer: vi.fn(),
    querySourceFeatures: vi.fn((id: string) => sources.get(id)?.data.features ?? []),
    project: ([lon, lat]: number[]) => ({ x: lon * 1000, y: lat * 1000 }),
  };
  store.setMap(map as unknown as MapLibreMap);
  store.setLoaded(true);
  function finishZoom() {
    act(() => {
      zoom = easeTo.mock.calls.at(-1)![0].zoom;
      store.setZoom(zoom);
      events.dispatchEvent(new Event("zoomend"));
      events.dispatchEvent(new Event("moveend"));
    });
  }
  const idle = () => { events.dispatchEvent(new Event("idle")); };
  return { store, map, finishZoom, getClusterExpansionZoom, getClusterLeaves, idle };
}

const region = { cluster_key: "a", lon: 127, lat: 37, feature_count: 12_341 };
const near = { ...region, cluster_key: "b", lon: 127.001, feature_count: 4 };

it.each(["Enter", " "])("키보드 %s 확대 후 지역이 둘로 분리돼도 캔버스에 초점이 남는다", async key => {
  const { store, map, finishZoom } = fixture(8);
  render(<MapStoreContext value={store}>
    <VWorldServerClusters clusters={[region, near]} />
  </MapStoreContext>);
  const merged = await screen.findByRole("button", { name: /12345건/ });
  expect(merged.hasAttribute("data-kt-map-bubble")).toBe(true);
  merged.focus();
  fireEvent.keyDown(merged, { key });
  expect(map.easeTo).toHaveReturnedWith(map.getCanvas());
  finishZoom();
  await screen.findByRole("button", { name: /12341건/ });
  expect(screen.getAllByRole("button")).toHaveLength(2);
  expect(merged.isConnected).toBe(false);
  expect(document.activeElement).toBe(map.getCanvas());
});

it("인접한 지역은 키마다 한 번 합산하고 확대·필터 교체 뒤 옛 버튼을 제거한다", async () => {
  const { store, map } = fixture(8);
  const view = (clusters: typeof region[]) => (
    <StrictMode>
      <MapStoreContext value={store}>
        <VWorldServerClusters clusters={clusters} />
      </MapStoreContext>
    </StrictMode>
  );
  const { rerender, unmount } = render(view([
    region, near, region, { ...near, cluster_key: "outside", lon: 130 },
  ]));
  const merged = await screen.findByRole("button", { name: "feature 클러스터 12345건 — 눌러 확대" });
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(merged.textContent).toBe("1.2만건");
  expect(merged.style.fontSize).toBe("11px");
  expect([merged.style.width, merged.style.height, merged.tabIndex]).toEqual(["44px", "44px", 0]);
  expect(merged.dataset.featureCount).toBe("12345");
  expect(JSON.parse(merged.dataset.clusterKeys!).sort()).toEqual(["a", "b"]);
  fireEvent.keyDown(merged, { key: "Enter" });
  expect(map.easeTo).toHaveBeenCalledTimes(1);
  expect(map.easeTo.mock.calls[0][0].zoom).toBe(14);
  rerender(view([{ ...near, lon: 127.5 }]));
  const single = await screen.findByRole("button", { name: /4건/ });
  expect(merged.isConnected).toBe(false);
  expect(single.textContent).toBe("4건");
  fireEvent.keyDown(single, { key: " " });
  expect(map.easeTo).toHaveBeenLastCalledWith({ center: [127.5, 37], zoom: 11 }, expect.objectContaining({ featureExpansion: expect.any(Object) }));
  unmount();
  expect(screen.queryByRole("button")).toBeNull();
  fireEvent.click(single);
  expect(map.easeTo).toHaveBeenCalledTimes(2);
});

it.each([11, 12, 13])("서버 집계 줌 %i에서 44px 안쪽만 합치고 갱신 시 초점을 유지한다", async zoom => {
  const { store, map } = fixture(zoom);
  const view = (px: number, count: number) => (
    <MapStoreContext value={store}>
      <VWorldServerClusters clusters={[
        { ...region, feature_count: count },
        { ...near, lon: region.lon + px * 360 / (512 * 2 ** zoom) },
      ]} />
    </MapStoreContext>
  );
  const { rerender } = render(view(43, 10));
  await screen.findByRole("button", { name: /14건/ });
  rerender(view(45, 10));
  const button = await screen.findByRole("button", { name: /10건/ });
  button.focus();
  rerender(view(46, 33));
  expect(await screen.findByRole("button", { name: /33건/ })).toBe(button);
  expect(document.activeElement).toBe(button);
  fireEvent.click(button);
  expect(map.easeTo).toHaveBeenCalledTimes(1);
  expect(map.easeTo).toHaveBeenCalledWith({ center: [127, 37], zoom: zoom + 3 }, expect.objectContaining({ featureExpansion: expect.any(Object) }));
});

it("서버 집계 상한 위에서는 지역을 분리하고 클릭 확대는 17에서 멈춘다", async () => {
  const { store, map } = fixture(16);
  render(<MapStoreContext value={store}>
    <VWorldServerClusters clusters={[region, near]} />
  </MapStoreContext>);
  const buttons = await screen.findAllByRole("button");
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[0]);
  expect(map.easeTo).toHaveBeenCalledWith(expect.objectContaining({ zoom: 17 }), expect.objectContaining({ featureExpansion: expect.any(Object) }));
});

it("기존 교통시설도 일반 장소로 표시하고 같은 ID와 도형에 점을 겹치지 않는다", async () => {
  const { store, map } = fixture(16);
  const point = { feature_id: "a", kind: "place", name: "장소", lon: 127, lat: 37 };
  const stationWithHistory = {
    ...point, feature_id: "c", name: "주유소", lon: 127.4, category: "06030300",
    price_summary: [{ product_key: "gasoline", value_number: 1820, unit: "KRW/L" }],
  };
  const features: ClusterFeatureInput[] = [
    point, point,
    { ...point, feature_id: "b", name: "역", lon: 127.2, category: "06030300" },
    stationWithHistory,
    { ...point, feature_id: "d", name: "공원", kind: "area", geometry: {
      type: "Polygon", coordinates: [[[127, 37], [127, 38], [128, 37], [127, 37]]],
    } },
  ];
  render(<MapStoreContext value={store}>
    <VWorldFeatureClusters features={features} onSelectFeature={vi.fn()} />
  </MapStoreContext>);
  const place = await screen.findByRole("button", { name: "장소 (place)" });
  expect([place.style.width, place.style.fontSize]).toEqual(["33px", "19.5px"]);
  const station = screen.getByRole("button", { name: "역 (place)" });
  expect([station.style.width, station.style.fontSize]).toEqual(["33px", "19.5px"]);
  const fuel = screen.getByRole("button", { name: "주유소 (place)" });
  expect(fuel.style.width).toBe(place.style.width);
  expect(fuel.textContent).toContain("주유소");
  expect(fuel.textContent).not.toMatch(/1,?820/);
  expect(screen.getAllByRole("button").map(node => node.dataset.featureId).sort())
    .toEqual(["a", "b", "c", "d"]);
  const source = map.getSource("kor-feature-clusters");
  expect(source).toMatchObject({ clusterRadius: 44, clusterMaxZoom: 11 });
  expect(source?.data.features).toHaveLength(3);
});

it("개별 Feature 묶음도 중복 타일을 빼고 원본 개수와 풀림 줌을 쓴다", async () => {
  const { store, map, finishZoom } = fixture(10);
  const cluster = {
    type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [127, 37] },
    properties: { cluster: true, cluster_id: 3, point_count: 125_000, point_count_abbreviated: "125k" },
  };
  map.querySourceFeatures.mockReturnValue([cluster, cluster]);
  render(<MapStoreContext value={store}>
    <VWorldFeatureClusters features={[]} />
  </MapStoreContext>);
  const bubble = await screen.findByRole("button", { name: /125000건/ });
  expect(bubble.textContent).toBe("12만건");
  bubble.focus();
  fireEvent.keyDown(bubble, { key: " " });
  await waitFor(() => expect(map.easeTo).toHaveBeenCalledWith({ center: [127, 37], zoom: 16 }, expect.objectContaining({ featureExpansion: expect.any(Object) })));
  expect(map.easeTo).toHaveReturnedWith(map.getCanvas());
  map.querySourceFeatures.mockReturnValue([]);
  finishZoom();
  await waitFor(() => expect(bubble.isConnected).toBe(false));
  expect(document.activeElement).toBe(map.getCanvas());
});

const singleton = {
  feature_id: "poi-1", kind: "place", name: "청주공항", category: "06030300",
  lon: region.lon, lat: region.lat, marker_icon: "airport",
};
const one = { ...region, feature_count: 1, singleton };

it("서버 단일 건은 지역 키 대신 실제 Feature를 선택하고 이동·선택 갱신에도 초점을 유지한다", async () => {
  const { store, map } = fixture(8);
  const select = vi.fn();
  const next = vi.fn();
  const view = (lon: number, selected: string | null, onSelectFeature: (id: string) => void) => (
    <StrictMode>
      <MapStoreContext value={store}>
        <VWorldServerClusters
          clusters={[{ ...one, lon }, one, { ...one, cluster_key: "duplicate" }]}
          selectedFeatureId={selected}
          onSelectFeature={onSelectFeature}
        />
      </MapStoreContext>
    </StrictMode>
  );
  const { rerender, unmount } = render(view(127, null, select));
  const button = await screen.findByRole("button", { name: "청주공항 (place)" });
  expect(screen.getAllByRole("button")).toHaveLength(1);
  expect(button.dataset.featureId).toBe("poi-1");
  expect([button.style.width, button.style.fontSize, button.tabIndex]).toEqual(["33px", "19.5px", 0]);
  button.focus();
  fireEvent.click(button);
  expect(select.mock.calls).toEqual([["poi-1"]]);
  rerender(view(127.25, "poi-1", next));
  await waitFor(() => expect(button.dataset.center).toBe("[127.25,37]"));
  expect(button.style.outline).not.toBe("");
  expect(document.activeElement).toBe(button);
  for (const key of ["Enter", " "]) fireEvent.keyDown(button, { key });
  expect(next.mock.calls).toEqual([["poi-1"], ["poi-1"]]);
  expect(select).toHaveBeenCalledTimes(1);
  expect(map.easeTo).not.toHaveBeenCalled();
  unmount();
  fireEvent.click(button);
  expect(next).toHaveBeenCalledTimes(2);
});

it("단일 건과 인접 집계는 합산해 확대하고, 분리된 단일 건만 바로 선택한다", async () => {
  const { store, map, finishZoom } = fixture(8);
  const select = vi.fn();
  render(<MapStoreContext value={store}>
    <VWorldServerClusters clusters={[one, one, near]} onSelectFeature={select} />
  </MapStoreContext>);
  const bubble = await screen.findByRole("button", { name: /클러스터 5건/ });
  expect(bubble.dataset.featureCount).toBe("5");
  expect(JSON.parse(bubble.dataset.clusterKeys!).sort()).toEqual(["a", "b"]);
  bubble.focus();
  fireEvent.keyDown(bubble, { key: "Enter" });
  expect(map.easeTo).toHaveReturnedWith(map.getCanvas());
  expect(select).not.toHaveBeenCalled();
  finishZoom();
  const marker = await screen.findByRole("button", { name: "청주공항 (place)" });
  expect(screen.getByRole("button", { name: /클러스터 4건/ })).toBeDefined();
  fireEvent.keyDown(marker, { key: " " });
  expect(select).toHaveBeenCalledWith("poi-1");
  expect(map.easeTo).toHaveBeenCalledTimes(1);
});

it("상세가 없거나 건수가 다르면 기존 확대를 유지하고 이전 선택 핸들러를 제거한다", async () => {
  const { store, map } = fixture(8);
  const select = vi.fn();
  const view = (item: ServerClusterInput) => (
    <MapStoreContext value={store}>
      <VWorldServerClusters clusters={[item]} onSelectFeature={select} />
    </MapStoreContext>
  );
  const { rerender } = render(view(one));
  const original = await screen.findByRole("button", { name: "청주공항 (place)" });
  for (const item of [
    { ...one, feature_count: 2 }, { ...one, singleton: null },
    { ...one, singleton: { ...singleton, feature_id: " " } },
  ]) {
    rerender(view(item));
    const bubble = await screen.findByRole("button", { name: new RegExp(item.feature_count + "건") });
    fireEvent.click(bubble);
  }
  fireEvent.click(original);
  expect(map.easeTo).toHaveBeenCalledTimes(3);
  expect(select).not.toHaveBeenCalled();
});

it("동명 장소를 ID로 구분하고 Escape로 원래 마커에 초점을 돌린다", async () => {
  const { store } = fixture(16);
  const select = vi.fn();
  const point = { feature_id: "a", kind: "place", name: "매장", lon: 127, lat: 37 };
  render(<MapStoreContext value={store}>
    <VWorldFeatureClusters features={[point, { ...point, feature_id: "b" }]} onSelectFeature={select} />
  </MapStoreContext>);
  const [trigger] = await screen.findAllByRole("button", { name: "매장 (place)" });
  const rows = () => within(screen.getByRole("group", { name: /겹친 지점/ }))
    .getAllByRole("button", { name: "장소 매장" });
  trigger.focus();
  fireEvent.keyDown(trigger, { key: "Enter" });
  expect(rows().map(row => row.dataset.featureId)).toEqual(["a", "b"]);
  expect(document.activeElement).toBe(rows()[0]);
  fireEvent.keyDown(rows()[0], { key: "Escape" });
  expect(document.activeElement).toBe(trigger);
  expect(screen.queryByRole("group")).toBeNull();
  fireEvent.click(trigger);
  fireEvent.click(rows()[1]);
  expect(select.mock.calls).toEqual([["b"]]);
  expect(screen.queryByRole("group")).toBeNull();
});

function clusterLeaves(prefix: string) {
  return [1, 2].map(index => ({
    type: "Feature", geometry: { type: "Point", coordinates: [127, 37] },
    properties: { feature_id: prefix + index, name: prefix + index, kind: "place" },
  }));
}

async function pendingClusterSelection() {
  const { store, map, getClusterLeaves, getClusterExpansionZoom, idle } = fixture(17);
  const select = vi.fn();
  map.querySourceFeatures.mockReturnValue([1, 2].map(id => ({
    type: "Feature" as const, geometry: { type: "Point" as const, coordinates: [127 + id / 10, 37] },
    properties: { cluster: true, cluster_id: id, point_count: id + 1 },
  })));
  getClusterExpansionZoom.mockResolvedValue(NaN);
  let resolveFirst!: (leaves: ReturnType<typeof clusterLeaves>) => void;
  const first = new Promise<ReturnType<typeof clusterLeaves>>(resolve => { resolveFirst = resolve; });
  getClusterLeaves.mockImplementation((id: number) => id === 1 ? first : Promise.resolve(clusterLeaves("B")));
  const view = () => <MapStoreContext value={store}>
    <VWorldFeatureClusters features={[]} onSelectFeature={select} />
  </MapStoreContext>;
  const { rerender } = render(view());
  const a = await screen.findByRole("button", { name: /클러스터 2건/ });
  const b = screen.getByRole("button", { name: /클러스터 3건/ });
  return {
    a, b, map, select, getClusterExpansionZoom, getClusterLeaves, idle,
    replaceData: () => rerender(view()),
    finishFirst: async (size = 2) => {
      await act(async () => { resolveFirst(clusterLeaves("A").slice(0, size)); });
    },
  };
}

it("나중에 고른 묶음 B의 목록을 늦게 도착한 A가 교체하지 않는다", async () => {
  const { a, b, finishFirst, getClusterLeaves } = await pendingClusterSelection();
  fireEvent.click(a);
  await waitFor(() => expect(getClusterLeaves).toHaveBeenCalledWith(1, 2, 0));
  fireEvent.click(b);
  const row = await screen.findByText("B1");
  await finishFirst();
  expect(screen.getByText("B1")).toBe(row);
  expect(screen.queryByText("A1")).toBeNull();
});

it("목록을 닫은 뒤에는 대기 중인 다른 묶음의 단일 결과도 선택하지 않는다", async () => {
  const { a, b, select, finishFirst, getClusterLeaves } = await pendingClusterSelection();
  fireEvent.click(b);
  const row = await screen.findByText("B1");
  fireEvent.click(a);
  await waitFor(() => expect(getClusterLeaves).toHaveBeenCalledWith(1, 2, 0));
  fireEvent.keyDown(row, { key: "Escape" });
  expect(screen.queryByRole("group")).toBeNull();
  await finishFirst(1);
  expect(select).not.toHaveBeenCalled();
});

it("데이터를 교체하면 같은 마커와 좌표에서도 이전 조회를 무시한다", async () => {
  const { a, replaceData, finishFirst, getClusterLeaves } = await pendingClusterSelection();
  fireEvent.click(a);
  await waitFor(() => expect(getClusterLeaves).toHaveBeenCalledWith(1, 2, 0));
  replaceData();
  await finishFirst();
  expect(a.isConnected).toBe(true);
  expect(screen.queryByRole("group")).toBeNull();
});

it("후속 선택이 있으면 늦은 확대 응답으로 지도를 이동하지 않는다", async () => {
  const { a, b, map, getClusterExpansionZoom } = await pendingClusterSelection();
  let finishZoom!: (zoom: number) => void;
  getClusterExpansionZoom.mockReturnValueOnce(new Promise<number>(resolve => { finishZoom = resolve; }));
  map.getZoom = () => 10;
  fireEvent.click(a);
  fireEvent.click(b);
  await screen.findByText("B1");
  await act(async () => { finishZoom(16); });
  expect(map.easeTo).not.toHaveBeenCalled();
});

it("필터로 사라진 장소의 열린 목록을 닫고 남은 마커만 선택한다", async () => {
  const { store } = fixture(16);
  const select = vi.fn();
  const point = { feature_id: "a", kind: "place", name: "시장", lon: 127, lat: 37 };
  const features = [
    point, { ...point, feature_id: "b", name: "서점" },
    { ...point, feature_id: "c", name: "카페", lon: 127.2 },
  ];
  const view = (items: ClusterFeatureInput[]) => <MapStoreContext value={store}>
    <VWorldFeatureClusters features={items} onSelectFeature={select} />
  </MapStoreContext>;
  const { rerender } = render(view(features));
  const oldGroup = await screen.findByRole("button", { name: "시장 (place)" });
  const oldSingle = screen.getByRole("button", { name: "카페 (place)" });
  fireEvent.click(oldGroup);
  const row = screen.getByRole("button", { name: "장소 서점" });
  const popup = row.closest(".maplibregl-popup");
  expect(popup?.isConnected).toBe(true);
  rerender(view(features));
  expect(row.isConnected).toBe(true);

  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
  try {
    rerender(view([point]));
    expect(popup?.isConnected).toBe(false);
    expect(oldGroup.isConnected && oldSingle.isConnected).toBe(true);
    fireEvent.click(row);
    fireEvent.click(oldGroup);
    expect(screen.queryByRole("group")).toBeNull();
    fireEvent.keyDown(oldSingle, { key: "Enter" });
    expect(select).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersToNextFrame(); });
  } finally {
    vi.useRealTimers();
  }
  expect(oldGroup.isConnected || oldSingle.isConnected).toBe(false);
  fireEvent.click(oldGroup);
  fireEvent.click(oldSingle);
  expect(screen.queryByRole("group")).toBeNull();
  expect(select).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "시장 (place)" }));
  expect(select.mock.calls).toEqual([["a"]]);
});

it("교체 전 군집은 새 프레임이 준비되기 전까지 조회와 확대를 시작하지 않는다", async () => {
  const { a, map, replaceData, getClusterExpansionZoom, getClusterLeaves, idle } = await pendingClusterSelection();
  vi.useFakeTimers({ toFake: ["requestAnimationFrame", "cancelAnimationFrame"] });
  try {
    map.isSourceLoaded.mockReturnValue(false);
    replaceData();
    fireEvent.click(a);
    expect(getClusterExpansionZoom).not.toHaveBeenCalled();
    act(() => { vi.advanceTimersToNextFrame(); });
    fireEvent.keyDown(a, { key: "Enter" });
    expect(getClusterExpansionZoom).not.toHaveBeenCalled();
    expect(getClusterLeaves).not.toHaveBeenCalled();
    map.isSourceLoaded.mockReturnValue(true);
    idle();
    act(() => { vi.advanceTimersToNextFrame(); });
  } finally {
    vi.useRealTimers();
  }
  expect(a.isConnected).toBe(true);
  fireEvent.click(a);
  expect(getClusterExpansionZoom).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(getClusterLeaves).toHaveBeenCalledTimes(1));
});

it("지도 원본이 제거되면 열려 있던 목록의 행을 선택할 수 없다", async () => {
  const { b, map, select } = await pendingClusterSelection();
  fireEvent.click(b);
  const row = await screen.findByText("B1");
  map.removeSource("kor-feature-clusters");
  fireEvent.click(row);
  expect(select).not.toHaveBeenCalled();
  expect(screen.queryByRole("group")).toBeNull();
});

it("최종 범위의 조회가 끝나면 보이는 표식만 읽고 이동 중 필터가 바뀌면 취소한다", async () => {
  const { store, map } = fixture(14);
  const root = document.createElement("div");
  const box = new DOMRect(0, 0, 300, 200);
  root.getBoundingClientRect = () => box;
  root.innerHTML = '<b class="maplibregl-marker" data-feature-id="a"></b><b class="maplibregl-marker" data-kt-map-bubble data-feature-count="120"></b><b class="maplibregl-marker" data-feature-id="b"></b>';
  for (const [i, el] of Array.from(root.children).entries()) {
    el.getBoundingClientRect = () => new DOMRect(i * 200, 10, 20, 20);
  }
  Object.assign(map, {
    getContainer: () => root, isMoving: () => false, loaded: () => true,
    getCenter: () => ({ lng: 127, lat: 37 }),
  });
  const handlers = new Map<string, EventListener>();
  vi.spyOn(map, "on").mockImplementation((name, handler) => {
    if (typeof handler === "function") handlers.set(name, handler);
  });
  const view = (scope: string, ready: boolean) => <MapStoreContext value={store}>
    <ClusterZoomStatus viewport={{ lon: 127, lat: 37, zoom: 14 }} scope={scope} ready={ready} failed={false} />
  </MapStoreContext>;
  const { rerender } = render(view("first", false));
  const event = Object.assign(new Event("moveend"), { featureExpansion: { center: [127, 37], zoom: 14 } });
  act(() => { handlers.get("movestart")!(event); handlers.get("moveend")!(event); });
  expect(screen.getByRole("status").textContent).toBe("");
  rerender(view("first", true));
  await waitFor(() => expect(screen.getByRole("status").textContent).toContain("지점 1개와 묶음 1개"));
  act(() => handlers.get("movestart")!(event));
  rerender(view("other", true));
  act(() => handlers.get("moveend")!(event));
  expect(screen.getByRole("status").textContent).toBe("");
});
