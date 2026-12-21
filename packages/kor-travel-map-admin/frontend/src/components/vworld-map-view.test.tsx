// @vitest-environment jsdom
import { cleanup, render } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { VWorldMapView as SharedVWorldMapView } from "vworld-map-web";
import { mapStatusFallback } from "@kor-travel/ui/map-engine";
import { VWorldMapView } from "./vworld-map-view";

vi.mock("vworld-map-web", () => ({
  VWorldMapView: vi.fn(() => null),
  useMap: () => null,
  getVWorldStyle: vi.fn(),
  getVWorldTileUrl: vi.fn(),
  getVWorldMaxZoom: vi.fn(),
  redactVWorldUrl: vi.fn(),
}));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function lastProps() {
  const call = vi.mocked(SharedVWorldMapView).mock.calls.at(-1);
  if (!call) throw new Error("upstream map이 렌더되지 않았습니다.");
  return call[0];
}

const center: [number, number] = [126.978, 37.5665];

it.each([undefined, "", "   ", "CHANGE_ME"])(
  "설정되지 않은 키 %s는 public mapStyle로 외부 타일 없는 지도를 사용한다",
  (apiKey) => {
    render(
      <VWorldMapView apiKey={apiKey} center={center} zoom={14} maxZoom={22} />,
    );
    expect(lastProps()).toMatchObject({
      apiKey: "",
      center,
      zoom: 14,
      maxZoom: 22,
      mapStyle: { version: 8, sources: {}, layers: [{ type: "background" }] },
    });
  },
);

it("빈 style 참조는 재렌더와 별도 지도 인스턴스 사이에서 안정적이다", () => {
  const { rerender } = render(
    <VWorldMapView apiKey="" center={center} zoom={14} />,
  );
  const initialStyle = lastProps().mapStyle;
  rerender(<VWorldMapView apiKey=" " center={[127, 37]} zoom={15} />);
  expect(lastProps().mapStyle).toBe(initialStyle);
  render(<VWorldMapView apiKey={undefined} center={center} zoom={12} />);
  expect(lastProps().mapStyle).toBe(initialStyle);
});

it("실제 키는 upstream 기본 VWorld style을 사용하고 키 변경 시 빈 style로 복귀한다", () => {
  const { rerender } = render(
    <VWorldMapView apiKey="fixture-key" center={center} zoom={14} />,
  );
  expect(lastProps().apiKey).toBe("fixture-key");
  expect(lastProps().mapStyle).toBeUndefined();
  rerender(<VWorldMapView apiKey="" center={center} zoom={14} />);
  expect(lastProps().apiKey).toBe("");
  expect(lastProps().mapStyle).toMatchObject({ sources: {} });
});

it("지도 표시 불가는 공용 판(MapStatusOverlay)으로 — 엔진 load 상한·로딩 판·errorFallback을 넘기고 옛 fallback은 쓰지 않는다", () => {
  const { container } = render(
    <VWorldMapView apiKey="fixture-key" center={center} zoom={14} testId="map" />,
  );
  const props = lastProps();
  expect(props.loadTimeoutMs).toBe(15_000);
  expect(props.errorFallback).toBe(mapStatusFallback);
  expect(props.loadingSkeleton).toBeTruthy();
  expect(props).not.toHaveProperty("fallback");
  // 판은 position:absolute로 가장 가까운 위치 지정 조상을 덮는다 — 감싼 영역이 그 조상이고 초점을 돌려받는다.
  const region = container.querySelector('[data-testid="map"]') as HTMLElement;
  expect(region.getAttribute("role")).toBe("region");
  expect(region.getAttribute("tabindex")).toBe("-1");
  expect(region.style.position).toBe("relative");
});

it("호출자가 준 position은 그대로 둔다", () => {
  const { container } = render(
    <VWorldMapView apiKey="" center={center} zoom={14} testId="map" style={{ position: "absolute" }} />,
  );
  const region = container.querySelector('[data-testid="map"]') as HTMLElement;
  expect(region.style.position).toBe("absolute");
});

it("지도 화면의 absolute 배치 class는 inline position으로 덮지 않는다", () => {
  const { container } = render(
    <VWorldMapView apiKey="" center={center} zoom={14} testId="map" className="absolute inset-0 h-full w-full" />,
  );
  const region = container.querySelector('[data-testid="map"]') as HTMLElement;
  expect(region.style.position).toBe("");
});

it("한 페이지의 각 지도에서 건너뛰기는 자신의 도착점으로 이동한다", () => {
  const { getAllByRole, container } = render(<>
    <VWorldMapView apiKey="" center={center} zoom={14} />
    <VWorldMapView apiKey="" center={center} zoom={13} />
  </>);
  const targets = container.querySelectorAll('[data-slot="map-marker-skip-target"]');
  const links = getAllByRole("link", { name: "지도 건너뛰기" });
  expect(links).toHaveLength(2);
  links.forEach((link, index) => {
    link.click();
    expect(document.activeElement).toBe(targets[index]);
  });
});
