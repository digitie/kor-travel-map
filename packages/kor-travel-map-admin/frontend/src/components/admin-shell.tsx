"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import {
  ActivityIcon,
  AlertTriangleIcon,
  ArchiveIcon,
  CalendarClockIcon,
  ChartNoAxesCombinedIcon,
  DatabaseIcon,
  FolderTreeIcon,
  GitCompareArrowsIcon,
  HomeIcon,
  LayersIcon,
  LinkIcon,
  ListChecksIcon,
  MapIcon,
  MapPinnedIcon,
  RadarIcon,
  RouteIcon,
  SettingsIcon,
  SparklesIcon,
  UploadCloudIcon,
  WorkflowIcon,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import {
  AdminBrandLink,
  AdminLogoutButton,
  AdminPageTitle,
  AdminShell as CommonAdminShell,
} from "@kor-travel/ui/admin-shell";
import { AdminIdentity, adminIdentityRoles } from "@kor-travel/ui/admin-identity";
import { AdminRolesNotice } from "@kor-travel/ui/admin-roles-notice";
import { AppMenu, type AppMenuLinkProps } from "@kor-travel/ui/app-menu";
import { QueryClientContext, QueryClientProvider } from "@tanstack/react-query";
import { usePathname, useSearchParams } from "next/navigation";
import { Suspense, use, useMemo, useState, type ReactNode } from "react";

import { useMapAdminRoles } from "@/api/adminSettings";
import { AdminLeaveProvider, useAdminLeaveRequest } from "@/components/admin-leave-guard";
import { MapMenuSession, useMenuCapabilities } from "@/components/map-menu-session";
import { HelpTip } from "@/components/help-tip";
import {
  beginAdminLogout,
  cancelPendingAdminLogout,
  publishAdminLogout,
} from "@/lib/admin-auth-events";
import {
  mapAdminMenu,
  activeAdminNavItem,
  type AdminNavHref,
} from "@/lib/admin-nav";
import { cn } from "@/lib/utils";

/** nav 항목 아이콘 — 라벨·그룹·href 정본은 `lib/admin-nav.ts`. */
const NAV_ICONS: Record<AdminNavHref, LucideIcon> = {
  "/": HomeIcon,
  "/features": MapIcon,
  "/admin/features": DatabaseIcon,
  "/admin/features/dedup-reviews": GitCompareArrowsIcon,
  "/admin/manual-provider-dedup": GitCompareArrowsIcon,
  "/admin/features/enrichment-reviews": LinkIcon,
  "/admin/ai-research": SparklesIcon,
  "/admin/issues": AlertTriangleIcon,
  "/admin/features/curated": SparklesIcon,
  "/admin/curations/candidates": ListChecksIcon,
  "/curated-features": MapPinnedIcon,
  "/ops": ActivityIcon,
  "/ops/dagster": DatabaseIcon,
  "/ops/pipeline?tab=schedules": ListChecksIcon,
  "/ops/logs?tab=api": LinkIcon,
  "/ops/pipeline": WorkflowIcon,
  "/ops/collections": CalendarClockIcon,
  "/ops/datasets": LayersIcon,
  "/ops/resources": ChartNoAxesCombinedIcon,
  "/admin/offline-uploads": UploadCloudIcon,
  "/admin/poi-cache-targets": RouteIcon,
  "/ops/cache-target-streams": ActivityIcon,
  "/admin/ops/geo-releases": RadarIcon,
  "/ops/logs": ActivityIcon,
  "/ops/consistency": RadarIcon,
  "/admin/files": FolderTreeIcon,
  "/admin/backups": ArchiveIcon,
  "/admin/settings/audit": SettingsIcon,
  "/admin/settings/credentials": SettingsIcon,
  "/admin/api-test": ActivityIcon,
  "/admin/settings": SettingsIcon,
};

function MapMenuLink(props: AppMenuLinkProps) {
  const guard = useAdminLeaveRequest();
  return (
    <Link
      {...props}
      onNavigate={(event) => {
        const leave = guard?.current();
        if (!leave) return;
        event.preventDefault();
        if (props.href !== window.location.pathname + window.location.search)
          void leave(props.href);
      }}
    />
  );
}

function MapMenu({ location }: { location: string }) {
  const capabilities = useMenuCapabilities();
  const groups = useMemo(() => mapAdminMenu(capabilities, (href) => {
    const Icon = NAV_ICONS[href];
    return <Icon aria-hidden="true" className="size-4" />;
  }), [capabilities]);
  return (
    <AppMenu
      selection="solid"
      groups={groups}
      activeItemId={activeAdminNavItem(location)?.href ?? null}
      label="주요 메뉴"
      linkComponent={MapMenuLink}
      testId="map-common-menu"
    />
  );
}

function MapRouteMenu({ pathname }: { pathname: string }) {
  const search = useSearchParams();
  return <MapMenu location={pathname + "?" + search.toString()} />;
}

/** 기존 접힘 저장 키("1"/"0")를 그대로 쓴다 — 공통 셸이 같은 형식을 유지한다. */
const SIDEBAR_COLLAPSED_KEY = "kor-travel-map:sidebar-collapsed";
const MAIN_CONTENT_ID = "main-content";

const SHELL_LABELS = {
  openMenu: "메뉴 열기",
  closeMenu: "메뉴 닫기",
  menu: "주요 메뉴",
  skipToContent: "본문으로 건너뛰기",
  collapseRail: "좌측 메뉴 접기",
  expandRail: "좌측 메뉴 펼치기",
} as const;

/** 상단 바 동작의 모든 버튼에 모바일 터치 표적 하한(44px)을 건다. */
const shellActionTouchTargetClasses =
  "max-md:[&_button]:min-h-11 max-md:[&_button]:min-w-11";

export type AdminShellProps = {
  /** 페이지 이름. 상단 바 h1은 "영역 - 페이지" 한 줄이다. */
  title: string;
  /** 상단 바의 작은 한 줄 설명(좁은 폭에서는 말줄임, 전체 문장은 title 속성). */
  description?: string;
  /** "영역" 명시 오버라이드 — 생략하면 nav 그룹을 pathname longest-prefix로 유도한다. */
  section?: string;
  help?: ReactNode;
  helpVariant?: "help" | "info";
  /** 지도처럼 작업면을 먼저 보여야 하는 화면의 본문 여백만 줄인다. */
  compact?: boolean;
  /**
   * 본문 맨 위 한 줄 메타(상태·저장소 경로·건수 묶음 등). 상단 바는 한 줄이라 여러 값을
   * 담는 요약은 여기 둔다. text-secondary 한 줄 — 제목을 반복하는 badge는 넣지 않는다.
   */
  meta?: ReactNode;
  /**
   * 상단 바 오른쪽 동작. 라벨은 `ShellActionLabel`로 감싸 좁은 폭에서 아이콘만 남긴다
   * (접근성 이름은 유지). primary ≤ 1 + secondary ≤ 2 (design.md).
   */
  actions?: ReactNode;
  children: ReactNode;
};

/** 셸 없이 그리는 경로. 로그인하기 전과 임시 비밀번호를 바꾸기 전에는 메뉴를 보이지 않는다. */
const SHELL_FREE_PATHS: ReadonlySet<string> = new Set(["/login", "/password"]);

/**
 * 관리자 화면 공통 프레임. 루트 레이아웃에 **한 번만** 두어 페이지 이동 사이에도 같은 셸이
 * 살아 있게 한다. 페이지마다 셸을 그리면 이동할 때 셸이 다시 마운트되어, 공통 셸의
 * "drawer로 이동하면 본문에 포커스" 상태가 사라지고 포커스가 BODY로 떨어진다.
 * 이동은 `navigationKey={pathname}`으로 알린다. 제목·설명·동작은 페이지의 `AdminShell`이
 * `AdminPageTitle`로 채우고, 서버 렌더 첫 화면에는 nav 정본의 영역·라벨을 쓴다.
 */
export function AdminShellFrame({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  if (SHELL_FREE_PATHS.has(pathname)) return children;
  return (
    <AdminLeaveProvider>
      <MapMenuSession>
        <ShellContent pathname={pathname}>{children}</ShellContent>
      </MapMenuSession>
    </AdminLeaveProvider>
  );
}

function ShellContent({ pathname, children }: { pathname: string; children: ReactNode }) {
  const activeItem = activeAdminNavItem(pathname);
  return (
    <CommonAdminShell
      area={activeItem?.section}
      brand={({ collapsed }) => (
        <AdminBrandLink
          ariaLabel="kor-travel-map"
          brand="kor-travel-map"
          className="rounded-kt-control text-kt-text-primary"
          collapsed={collapsed}
          compact="ktm"
          href="/"
          linkComponent={MapMenuLink}
        />
      )}
      collapsedStorageKey={SIDEBAR_COLLAPSED_KEY}
      labels={SHELL_LABELS}
      mainId={MAIN_CONTENT_ID}
      menu={
        <Suspense fallback={<MapMenu location={pathname} />}>
          <MapRouteMenu pathname={pathname} />
        </Suspense>
      }
      navigationKey={pathname}
      railFooter={({ collapsed }) => (
        <>
          <MapIdentity collapsed={collapsed} />
          <ButtonLogout collapsed={collapsed} />
        </>
      )}
      railTone="brand"
      railService="map"
      testId="map-admin-shell"
      title={activeItem?.label}
    >
      <MapRolesNotice />
      {children}
    </CommonAdminShell>
  );
}

/**
 * 페이지 쪽 셸 내용. 상단 바(제목·설명·동작)는 레이아웃의 `AdminShellFrame`에 등록하고,
 * 본문 여백·meta 줄은 여기서 그린다. 프레임 밖에서는 상단 바만 직접 그린다.
 */
export function AdminShell({
  title,
  description,
  section,
  help,
  helpVariant,
  compact = false,
  meta,
  actions,
  children,
}: AdminShellProps) {
  const pathname = usePathname();
  const area = section ?? activeAdminNavItem(pathname)?.section;
  // 상단 바 동작은 공용 `AdminPageTitle`이 레이아웃의 셸로 올려 그리므로 이 페이지의 provider 밖에서
  // 렌더된다. 운영 화면은 `MapOpsSession`이 세션 전용 QueryClient를 두기 때문에, 그대로 두면 상단 바의
  // 요청 생성 dialog는 앱 루트 캐시를, 본문(타임라인·상세)은 세션 캐시를 따로 보고 서로의 무효화가
  // 닿지 않는다. 페이지가 보는 QueryClient를 상단 바 동작에 다시 건다. QueryClient 외 페이지 context
  // (`MapControlSession`의 Access·OpsActionStateProvider 등)는 여전히 상단 바에 닿지 않으므로
  // 그것이 필요한 동작은 상단 바가 아니라 본문에 둔다.
  const queryClient = use(QueryClientContext);
  // md 미만에서는 상단 바 동작 라벨이 숨어(`ShellActionLabel`) 32px 아이콘 버튼만 남는다.
  // 터치 표적 하한 44px(WCAG 2.5.5)을 그 폭에서만 min-size로 보장한다 — 데스크톱 밀도는
  // 그대로다. 상단 바는 min-h-12(48px)라 한 줄을 유지한다.
  const shellActions =
    help || actions ? (
      <div
        className={cn("flex items-center gap-1", shellActionTouchTargetClasses)}
        data-slot="map-shell-actions"
      >
        {help ? (
          <HelpTip label={title} variant={helpVariant}>
            {help}
          </HelpTip>
        ) : null}
        {actions && queryClient ? (
          <QueryClientProvider client={queryClient}>{actions}</QueryClientProvider>
        ) : (
          actions
        )}
      </div>
    ) : undefined;

  return (
    <>
      <AdminPageTitle
        actions={shellActions}
        area={area}
        description={description}
        title={title}
      />
      <div
        className={cn(
          "min-w-0 px-4 md:px-6",
          compact ? "py-3" : "py-4 md:py-6",
        )}
        data-slot="admin-shell-content"
      >
        {meta ? (
          <div
            className="mb-4 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-text-secondary"
            data-slot="admin-shell-meta"
          >
            {meta}
          </div>
        ) : null}
        {children}
      </div>
    </>
  );
}

/**
 * rail 하단 계정·권한(공용 AdminIdentity). 역할은 BFF 세션 역할을 API가 판정한 `GET /v1/admin/me`다.
 * 확인 중에는 비워 둔다(관리자로 미리 보이지 않는다). 응답 형식이 틀리면 "권한 확인 불가", `/me` 자체가
 * 실패하면(옛 API·일시 오류) 역할을 알 수 없으므로 같은 "권한 확인 불가"로 보인다 — 관리자로 가정하지 않는다.
 */
function MapIdentity({ collapsed = false }: { collapsed?: boolean }) {
  const { identity, roles } = useMapAdminRoles();
  if (identity.isPending) return null;
  const actor = identity.data?.data?.actor;
  return (
    <AdminIdentity
      collapsed={collapsed}
      name={typeof actor === "string" ? actor : undefined}
      roles={roles.status === "pending" ? [] : adminIdentityRoles(roles)}
      rolesStatus={roles.status === "pending" ? "malformed" : roles.status}
      testId="map-admin-identity"
    />
  );
}

/** `/v1/admin/me` 역할 형식 오류 안내(AC-17). 셸·로그아웃·읽기 화면은 그대로 두고 본문 위에 보인다. */
function MapRolesNotice() {
  const { identity, roles } = useMapAdminRoles();
  return (
    <AdminRolesNotice
      onRetry={() => void identity.refetch()}
      retrying={identity.isFetching}
      status={roles.status}
      testId="map-admin-roles-notice"
    />
  );
}

function ButtonLogout({ collapsed = false }: { collapsed?: boolean }) {
  const guard = useAdminLeaveRequest();
  const [error, setError] = useState<string | null>(null);
  // 버튼 자체의 중복 클릭은 공통 셸이, 탭의 401 이동과 로그아웃 경합은 Map이 막는다.
  async function logout() {
    const leave = guard?.current();
    if (leave && !(await leave())) return;
    if (!beginAdminLogout()) return;
    setError(null);
    try {
      const response = await fetch("/api/auth/logout", {
        method: "POST",
        signal: AbortSignal.timeout(5000),
      });
      if (!response.ok) throw new Error("logout failed");
      publishAdminLogout();
      window.location.assign("/login");
    } catch {
      cancelPendingAdminLogout();
      setError("로그아웃하지 못했습니다. 다시 시도해 주세요.");
    }
  }
  return (
    <AdminLogoutButton
      className="rounded-kt-control text-kt-text-secondary hover:bg-kt-surface-subtle hover:text-kt-text-primary active:bg-kt-surface-muted [&_svg]:text-kt-icon"
      collapsed={collapsed}
      error={error}
      onLogout={logout}
    />
  );
}
