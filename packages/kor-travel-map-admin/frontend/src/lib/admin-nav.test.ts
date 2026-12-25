import { formatAdminTitle } from "@kor-travel/ui/admin-shell";
import { describe, expect, it } from "vitest";

import {
  ADMIN_NAV_GROUPS,
  activeAdminNavItem,
  adminAreaFor,
  adminDocumentTitle,
  adminSubpageDocumentTitle,
  formatAreaTitle,
  mapAdminMenu,
} from "./admin-nav";

describe("admin nav 정본", () => {
  it.each([
    ["Feature 관리", "중복 검토"],
    ["", "홈"],
    [undefined, "홈"],
    ["개요", ""],
    ["설정", "설정"],
    ["  시스템 ", " 백업  "],
    [null, null],
  ])("formatAreaTitle(%j, %j)는 공통 formatAdminTitle과 같다", (area, page) => {
    expect(formatAreaTitle(area, page)).toBe(formatAdminTitle(area, page));
  });

  it.each([
    ["/", "개요"],
    ["/features", "Feature 관리"],
    ["/features/abc-123", "Feature 관리"],
    ["/admin/features/new", "Feature 관리"],
    ["/admin/features/dedup-reviews", "Feature 관리"],
    ["/ops/pipeline", "지도 데이터"],
    ["/ops/collections/feature_event_kma_schedule", "수집 파이프라인"],
    ["/admin/ops/geo-releases", "지도 데이터"],
    ["/ops/logs", "모니터링"],
    ["/admin/settings", "시스템"],
  ])("%s의 영역은 %s", (pathname, area) => {
    expect(adminAreaFor(pathname)).toBe(area);
  });

  it("하위 경로는 가장 긴 prefix nav 항목을 고른다", () => {
    expect(activeAdminNavItem("/admin/features/curated/x")?.href).toBe(
      "/admin/features/curated",
    );
    // `/features`가 `/admin/features`의 접두가 아니듯, 이름만 비슷한 경로는 맞지 않는다.
    expect(activeAdminNavItem("/featuresX")).toBeUndefined();
    expect(adminAreaFor("/login")).toBeUndefined();
  });

  it("문서 제목은 상단 바와 공용 셸이 정하는 '영역 - 페이지'와 같다", () => {
    expect(adminDocumentTitle("/admin/backups", "백업")).toBe(
      "시스템 - 백업",
    );
    expect(adminDocumentTitle("/", "홈")).toBe(
      "개요 - 홈",
    );
  });

  it.each([
    ["/features/abc-123", "Feature 관리 - Feature 상세 abc-123"],
    ["/features/a%3Ab", "Feature 관리 - Feature 상세 a:b"],
    ["/ops/collections/load", "수집 파이프라인 - 수집 부하"],
    ["/ops/collections/some_schedule", "수집 파이프라인 - 수집 설명"],
    ["/ops/collections", undefined],
    ["/features", undefined],
    ["/admin/features/new", undefined],
  ])("%s의 탭 제목은 %j다", (pathname, title) => {
    expect(adminSubpageDocumentTitle(pathname)).toBe(title);
  });

  it("수집 파이프라인 메뉴는 Common 정의를 Map 경로·순서·라벨로 고정한다", () => {
    // live e2e(`e2e/live/_admin-nav.ts`)는 메뉴 링크의 aria-label로 h1을 찾는다 — 그 값이
    // Common 업그레이드로 조용히 바뀌지 않도록 여기서 정확한 목록을 고정한다.
    const group = ADMIN_NAV_GROUPS.find((g) => g.group === "수집 파이프라인");
    expect(group?.section).toBe("수집 파이프라인");
    expect(group?.items.map(({ href, label }) => ({ href, label }))).toEqual([
      { href: "/ops", label: "운영 개요" },
      { href: "/ops/dagster", label: "Dagster 카탈로그" },
      { href: "/ops/pipeline?tab=schedules", label: "스케줄·센서" },
      { href: "/ops/collections", label: "수집 일정" },
      { href: "/ops/datasets", label: "데이터셋 신선도" },
      { href: "/ops/resources", label: "자원·실시간 지표" },
    ]);
    expect(ADMIN_NAV_GROUPS.find(g => g.group === "지도 데이터")?.items).toEqual([
      { href: "/ops/pipeline", label: "파이프라인" },
      { href: "/admin/offline-uploads", label: "오프라인 업로드" },
      { href: "/admin/poi-cache-targets", label: "POI 캐시 대상" },
      { href: "/ops/cache-target-streams", label: "캐시 전파 스트림" },
      { href: "/admin/ops/geo-releases", label: "geo 릴리스" },
      { href: "/ops/consistency", label: "정합성 점검" },
    ]);
  });

  it("nav href는 중복이 없다", () => {
    const hrefs = ADMIN_NAV_GROUPS.flatMap((group) =>
      group.items.map((item) => item.href),
    );
    expect(new Set(hrefs).size).toBe(hrefs.length);
    expect(hrefs).toHaveLength(31);
  });
});

it("권한 확인 전에도 앱 확장과 제목을 보존하고 호출과 저장 로그는 독립적으로 표시한다", () => {
  const links = (caps: string[]) => mapAdminMenu(caps).flatMap(g => g.items.map(i => i.href));
  expect(links([])).toContain("/ops/pipeline");
  expect(links([])).not.toContain("/ops/logs");
  expect(links([])).not.toContain("/ops/collections");
  expect(links(["dagster"])).toContain("/ops/collections");
  expect(links(["calls"])).toContain("/ops/logs?tab=api");
  expect(links(["calls", "live"])).not.toContain("/ops/logs");
  expect(links(["logs"])).toContain("/ops/logs");
  expect(links(["logs"])).not.toContain("/ops/logs?tab=api");
});

it("rail 메뉴는 공용 buildAdminMenu 순서·이름을 따르고 nav 정본과 같은 링크를 낸다", () => {
  const all = ["overview", "dagster", "datasets", "resources", "calls", "logs"];
  const menu = mapAdminMenu(all);
  expect(menu.map((group) => [group.id, group.label ?? null])).toEqual([
    ["home", null],
    ["features", "Feature 관리"],
    ["ops-pipeline", "수집 파이프라인"],
    ["ops-monitoring", "모니터링"],
    ["ops-extensions", "지도 데이터"],
    ["system", "시스템"],
    ["admin-security", "보안·감사"],
  ]);
  const flat = (groups: readonly { items: readonly { label?: string; href?: string }[] }[]) =>
    groups.flatMap((group) => group.items.map(({ href, label }) => ({ href, label })));
  expect(flat(menu)).toEqual(flat(ADMIN_NAV_GROUPS));
});

it("표준 항목은 공용 아이콘을 쓰고 앱 전용 항목만 Map 아이콘을 받는다", () => {
  const asked: string[] = [];
  const all = ["overview", "dagster", "datasets", "resources", "calls", "logs"];
  const menu = mapAdminMenu(all, (href) => {
    asked.push(href);
    return "map-icon";
  });
  const own = ["features", "ops-extensions"];
  for (const group of menu)
    for (const item of group.items) {
      expect(item.icon, item.label).toBeTruthy();
      expect(item.icon === "map-icon", item.label).toBe(own.includes(group.id));
    }
  expect(asked).toHaveLength(16);
});
