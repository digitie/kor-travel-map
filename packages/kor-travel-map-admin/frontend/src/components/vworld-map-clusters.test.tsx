// @vitest-environment jsdom
// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { Map as MapLibreMap } from "maplibre-gl";
import { StrictMode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { MapStore, MapStoreContext } from "vworld-map-web";

import { VWorldFeatureClusters, VWorldServerClusters, type ClusterFeatureInput } from "./vworld-map-view";

// WebGL과 지도 이동만 대역으로 두고 화면 병합은 설치된 VWorld ClusterLayer를 거친다.
vi.mock("maplibre-gl", async importOriginal => ({
  ...(await importOriginal<typeof import("maplibre-gl")>()),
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
    addSource: (id: string, source: { data: GeoJSON.FeatureCollection }) =>
      sources.set(id, Object.assign(source, {
        getClusterExpansionZoom,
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
  return { store, map, finishZoom };
}

const region = { cluster_key: "a", lon: 127, lat: 37, feature_count: 12_341 };
const near = { ...region, cluster_key: "b", lon: 127.001, feature_count: 4 };

it.each(["Enter", " "])("키보드 %s 확대 후 지역이 둘로 분리돼도 캔버스에 초점이 남는다", async key => {
  const { store, map, finishZoom } = fixture(8);
  render(<MapStoreContext value={store}>
    <VWorldServerClusters clusters={[region, near]} />
  </MapStoreContext>);
  const merged = await screen.findByRole("button", { name: /12345건/ });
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
  expect(map.easeTo).toHaveBeenLastCalledWith({ center: [127.5, 37], zoom: 10 });
  unmount();
  expect(screen.queryByRole("button")).toBeNull();
  fireEvent.click(single);
  expect(map.easeTo).toHaveBeenCalledTimes(2);
});

it("13단계에서 반경 44px 안쪽만 합치고 같은 지역의 숫자와 위치는 초점을 유지하며 바꾼다", async () => {
  const { store, map } = fixture(13);
  const view = (px: number, count: number) => (
    <MapStoreContext value={store}>
      <VWorldServerClusters clusters={[
        { ...region, feature_count: count },
        { ...near, lon: region.lon + px * 360 / (512 * 2 ** 13) },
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
  expect(map.easeTo).toHaveBeenCalledWith({ center: [127, 37], zoom: 15 });
});

it("같은 지역도 병합 상한 위에서는 각각 표시하고 클릭 확대는 17에서 멈춘다", async () => {
  const { store, map } = fixture(16);
  render(<MapStoreContext value={store}>
    <VWorldServerClusters clusters={[region, near]} />
  </MapStoreContext>);
  const buttons = await screen.findAllByRole("button");
  expect(buttons).toHaveLength(2);
  fireEvent.click(buttons[0]);
  expect(map.easeTo).toHaveBeenCalledWith(expect.objectContaining({ zoom: 17 }));
});

it("장소·교통·가격의 실제 크기와 가격 정보를 유지하며 같은 ID와 도형에 점을 겹치지 않는다", async () => {
  const { store, map } = fixture(16);
  const point = { feature_id: "a", kind: "place", name: "장소", lon: 127, lat: 37 };
  const features: ClusterFeatureInput[] = [
    point, point,
    { ...point, feature_id: "b", name: "역", lon: 127.2, category: "06030300" },
    { ...point, feature_id: "c", name: "주유소", lon: 127.4, kind: "price", price_summary: [{
      provider: "kor-travel-transport", product_key: "gasoline", price_domain: "opinet_gas_station",
      unit: "KRW/L", value_number: 1820, observed_at: "2026-07-27T00:00:00Z",
    }] },
    { ...point, feature_id: "d", name: "공원", kind: "area", geometry: {
      type: "Polygon", coordinates: [[[127, 37], [127, 38], [128, 37], [127, 37]]],
    } },
  ];
  render(<MapStoreContext value={store}>
    <VWorldFeatureClusters features={features} onSelectFeature={vi.fn()} />
  </MapStoreContext>);
  const place = await screen.findByRole("button", { name: "장소 (place)" });
  expect([place.style.width, place.style.fontSize]).toEqual(["22px", "13px"]);
  const station = screen.getByRole("button", { name: "역 (place)" });
  expect([station.style.width, station.style.fontSize]).toEqual(["24px", "14px"]);
  const price = screen.getByRole("button", { name: /주유소.*휘 1,820/ });
  expect(price.style.width).toBe("24px");
  expect(screen.getAllByRole("button").map(node => node.dataset.featureId).sort())
    .toEqual(["a", "b", "c", "d"]);
  expect(map.getSource("kor-feature-clusters")?.data.features).toHaveLength(3);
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
  await waitFor(() => expect(map.easeTo).toHaveBeenCalledWith({ center: [127, 37], zoom: 16 }));
  expect(map.easeTo).toHaveReturnedWith(map.getCanvas());
  map.querySourceFeatures.mockReturnValue([]);
  finishZoom();
  await waitFor(() => expect(bubble.isConnected).toBe(false));
  expect(document.activeElement).toBe(map.getCanvas());
});
