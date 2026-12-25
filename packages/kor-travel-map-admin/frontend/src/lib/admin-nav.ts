/**
 * 관리자 nav 정본 — 그룹(= 상단 바 "영역")·메뉴 라벨·href의 단일 출처.
 * 셸(`components/admin-shell.tsx`)은 앱 전용 항목의 아이콘만 붙이고(표준 항목은 공용 아이콘), 페이지 metadata는
 * `adminDocumentTitle`로 상단 바와 같은 "영역 - 페이지" 형식의 문서 제목을 만든다.
 * 그룹 헤더는 비링크이며 href는 존치하는 canonical 화면만 가리킨다.
 * rail 메뉴는 공용 `buildAdminMenu`(홈 → 도메인 → 수집 파이프라인 → 모니터링 → 지도 데이터(공용 그룹 id `ops-extensions`) → 시스템,
 * 시스템 항목 이름은 공용 표준)로 만든다(`mapAdminMenu`).
 */
import { ADMIN_HOME_MENU_LABEL, adminHomeItem, buildAdminMenu } from "@kor-travel/ui/admin-menu";
import type { AppMenuGroup } from "@kor-travel/ui/app-menu";
import { activeOpsMenuId, opsMenuGroups } from "@kor-travel/ui/ops";
import type { ReactNode } from "react";


export const MAP_OPS_ROUTES = {
  overview: "/ops",
  dagster: "/ops/dagster",
  schedules: "/ops/pipeline?tab=schedules",
  datasets: "/ops/datasets",
  resources: "/ops/resources",
  calls: "/ops/logs?tab=api",
  logs: "/ops/logs",
} as const;

// 권한 확인 뒤에만 노출하는 운영 화면과 상세 링크.
export const MAP_FAILURES_HREF = "/ops/failures";
/** 수집 일정과 주기를 보고 바꾸는 화면(공용 이름 `OPS_COLLECTIONS_LABEL`). 켜고 끄기와 즉시 실행은 스케줄 탭에서 한다. */
export const MAP_COLLECTIONS_HREF = "/ops/collections";
export const mapRunHref = (id: string) => MAP_OPS_ROUTES.dagster + "?run=" + encodeURIComponent(id);
export const mapFailureHref = (id: string) => MAP_FAILURES_HREF + "?signature=" + encodeURIComponent(id);

const extensions = [
  { href: "/ops/pipeline", label: "파이프라인" },
  { href: "/admin/offline-uploads", label: "오프라인 업로드" },
  { href: "/admin/poi-cache-targets", label: "POI 캐시 대상" },
  { href: "/ops/cache-target-streams", label: "캐시 전파 스트림" },
  { href: "/admin/ops/geo-releases", label: "geo 릴리스" },
  { href: "/ops/consistency", label: "정합성 점검" },
] as const;

type OpsHref =
  | (typeof MAP_OPS_ROUTES)[keyof typeof MAP_OPS_ROUTES]
  | typeof MAP_COLLECTIONS_HREF
  | (typeof extensions)[number]["href"];

/** 앱 전용 링크 그룹(공용 id `ops-extensions`)의 표시 이름(ui 1.6.1 `extensionsLabel`, consumers §11). */
export const MAP_EXTENSIONS_LABEL = "지도 데이터";

const opsGroups = opsMenuGroups({
  capabilities: ["overview", "dagster", "datasets", "resources", "calls", "logs"],
  routes: MAP_OPS_ROUTES,
  collections: MAP_COLLECTIONS_HREF,
  extensions: extensions.map((item) => ({ ...item, id: item.href })),
  extensionsLabel: MAP_EXTENSIONS_LABEL,
});

const HOME_ITEMS = [{ href: "/", label: ADMIN_HOME_MENU_LABEL }] as const;
const FEATURE_GROUP = "Feature 관리";
const FEATURE_ITEMS = [
      { href: "/features", label: "Feature 지도" },
      { href: "/admin/features", label: "Feature 목록" },
      { href: "/admin/features/dedup-reviews", label: "중복 검토" },
      { href: "/admin/manual-provider-dedup", label: "수동/provider 중복 판정" },
      { href: "/admin/features/enrichment-reviews", label: "보강 검토" },
      { href: "/admin/ai-research", label: "AI 장소 조사" },
      { href: "/admin/issues", label: "이슈" },
      { href: "/admin/features/curated", label: "큐레이션 관리" },
      { href: "/admin/curations/candidates", label: "큐레이션 후보 검토" },
      { href: "/curated-features", label: "큐레이션 지도" },
] as const;
// 이름은 공용 `ADMIN_SYSTEM_MENU_LABELS`와 같다(메뉴는 helper가 라벨을 채운다).
const SYSTEM_ITEMS = [
  { href: "/admin/files", label: "파일 관리" },
  { href: "/admin/backups", label: "백업" },
  { href: "/admin/settings", label: "설정" },
  { href: "/admin/api-test", label: "API 점검" },
] as const;

const SECURITY_ITEMS = [
  { href: "/admin/settings/audit", label: "로그인·관리자 감사" },
  { href: "/admin/settings/credentials", label: "비밀번호·키" },
] as const;

export const ADMIN_NAV_GROUPS = [
  {
    group: null,
    section: "개요",
    items: HOME_ITEMS,
  },
  {
    group: FEATURE_GROUP,
    section: FEATURE_GROUP,
    items: FEATURE_ITEMS,
  },
  ...opsGroups.map(({ label, items }) => ({
    group: label ?? null,
    section: label ?? "",
    items: items.map(({ href, label }) => ({ href: href as OpsHref, label })),
  })),
  {
    group: "시스템",
    section: "시스템",
    items: SYSTEM_ITEMS,
  },
  { group: "보안·감사", section: "보안·감사", items: SECURITY_ITEMS },
] as const;

export type AdminNavHref = (typeof ADMIN_NAV_GROUPS)[number]["items"][number]["href"];

/** 공용 아이콘이 없는 앱 전용 항목. 나머지는 공용 메뉴가 아이콘을 정한다. */
export type AppNavHref =
  | (typeof FEATURE_ITEMS)[number]["href"]
  | (typeof extensions)[number]["href"];

type NavIcon = (href: AppNavHref) => ReactNode;

/**
 * rail 메뉴. 제목·활성 경로 판정은 정본(`ADMIN_NAV_GROUPS`)을 유지하고, 운영 메뉴 링크만 현재
 * 권한(capabilities)으로 좁힌다. 항목 id는 href다(`activeAdminNavItem`과 맞춘다).
 */
export function mapAdminMenu(
  capabilities: readonly string[],
  icon: NavIcon = () => undefined,
): AppMenuGroup[] {
  const link = ({ href, label }: { href: AppNavHref; label: string }) => ({
    id: href, href, label, icon: icon(href),
  });
  const collections = capabilities.includes("dagster") ? MAP_COLLECTIONS_HREF : undefined;
  const ops = opsMenuGroups({
    capabilities,
    routes: MAP_OPS_ROUTES,
    collections,
    extensions: extensions.map(link),
    extensionsLabel: MAP_EXTENSIONS_LABEL,
  }).map((group) => ({
    ...group,
    // 공용 항목의 이름과 아이콘은 그대로 두고 id만 Map의 현재 메뉴 판정(href)에 맞춘다.
    items: group.items.map((item) => ({ ...item, id: item.href ?? item.id })),
  }));
  const standard = (href: AdminNavHref) => ({ id: href, href });
  return buildAdminMenu({
    home: [adminHomeItem(standard("/"))],
    domains: [{ id: "features", label: FEATURE_GROUP, items: FEATURE_ITEMS.map(link) }],
    ops,
    security: { audit: standard("/admin/settings/audit"), credentials: standard("/admin/settings/credentials") },
    system: {
      files: standard("/admin/files"),
      backup: standard("/admin/backups"),
      settings: standard("/admin/settings"),
      apiCheck: standard("/admin/api-test"),
    },
  });
}

const ADMIN_NAV_ITEMS = ADMIN_NAV_GROUPS.flatMap((group) =>
  group.items.map((item) => ({ ...item, section: group.section })),
);

/** 쿼리 탭·상세 주소는 공용 판정에 맡기고 나머지는 가장 긴 경로를 쓴다. */
export function activeAdminNavItem(location: string) {
  const url = new URL(location, "https://local.invalid");
  if (
    url.pathname === "/ops/pipeline" &&
    url.searchParams.get("schedule") &&
    url.searchParams.get("tab") !== "events"
  ) {
    url.searchParams.set("tab", "schedules");
  }
  const id = activeOpsMenuId(opsGroups, url.pathname + url.search, {
    calls: ["/ops/logs/calls"],
  });
  if (id) {
    const current = opsGroups
      .flatMap((group) => group.items)
      .find((item) => item.id === id);
    return ADMIN_NAV_ITEMS.find((item) => item.href === current?.href);
  }
  return ADMIN_NAV_ITEMS.filter(
    ({ href }) =>
      url.pathname === href || (href !== "/ops" && url.pathname.startsWith(href + "/")),
  )
    .toSorted((a, b) => b.href.length - a.href.length)
    .at(0);
}

/** 상단 바 "영역" — pathname이 속한 nav 그룹 이름. */
export function adminAreaFor(pathname: string): string | undefined {
  return activeAdminNavItem(pathname)?.section;
}

/**
 * 공통 `formatAdminTitle`(`@kor-travel/ui/admin-shell`)과 같은 규칙의 "영역 - 페이지".
 * 그 모듈은 `"use client"`라 서버 컴포넌트의 `metadata`에서 호출할 수 없어 여기 둔다 —
 * 두 구현이 같은 문자열을 내는지는 `admin-nav.test.ts`가 고정한다.
 */
export function formatAreaTitle(
  area: string | null | undefined,
  page: string | null | undefined,
): string {
  const left = area?.trim() ?? "";
  const right = page?.trim() ?? "";
  if (!left) return right;
  if (!right || left === right) return left;
  return `${left} - ${right}`;
}

/**
 * 페이지 metadata용 문서 제목. 공용 `AdminShell`이 탭 제목을 상단 바와 같은 "영역 - 페이지"로
 * 맞추므로 여기서도 같은 글을 준다. 다르면 화면이 준비될 때 탭 제목이 바뀐다.
 */
export function adminDocumentTitle(href: string, page: string): string {
  return formatAreaTitle(adminAreaFor(href), page);
}

/**
 * 상단 바 제목과 다른 탭 제목을 쓰는 하위 화면. 여러 탭에서 구분되게 장소 ID나 화면 이름을 넣는다.
 * 페이지 metadata와 셸(`documentTitle`)이 같은 값을 쓴다. 나머지 화면은 `undefined`다.
 */
export function adminSubpageDocumentTitle(pathname: string): string | undefined {
  const feature = /^\/features\/([^/]+)$/.exec(pathname);
  if (feature) return adminDocumentTitle(pathname, `Feature 상세 ${decodePathSegment(feature[1])}`);
  if (pathname === `${MAP_COLLECTIONS_HREF}/load`) return adminDocumentTitle(pathname, "수집 부하");
  if (pathname.startsWith(`${MAP_COLLECTIONS_HREF}/`)) return adminDocumentTitle(pathname, "수집 설명");
  return undefined;
}

function decodePathSegment(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}
