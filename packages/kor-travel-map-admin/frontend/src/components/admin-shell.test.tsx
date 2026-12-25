// @vitest-environment jsdom
import { act, cleanup, fireEvent, render as renderBare, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const navigation = vi.hoisted(() => ({ pathname: "/admin/features/dedup-reviews", query: "" }));

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(navigation.query),
  usePathname: () => navigation.pathname,
}));

vi.mock("@/api/map-ops-actions", () => ({ readMapAccess: vi.fn() }));
// rail 하단 AdminIdentity는 `GET /v1/admin/me`(react-query)를 읽는다. 셸 시험은 세션을 고정한다.
// `body`를 바꾸면 응답 형식 오류(AC-17)를, `failed`를 켜면 `/me` 요청 실패를 흉내 낸다.
const identity = vi.hoisted(() => ({
  roles: ["viewer", "operator", "admin"] as string[],
  body: undefined as unknown,
  failed: false,
  refetch: (() => undefined) as () => void,
}));
vi.mock("@/api/adminSettings", async () => {
  const { useAdminRoles } = await import("@kor-travel/ui/admin-roles-notice");
  return {
    useMapAdminRoles: () => {
      const body = identity.body ?? { actor: "map-admin", roles: identity.roles };
      const query = identity.failed
        ? { isPending: false, isSuccess: false, isError: true, isFetching: false, data: undefined }
        : { isPending: false, isSuccess: true, isError: false, isFetching: false, data: { data: body } };
      const roles = useAdminRoles(query.isSuccess ? body : undefined, { pending: !query.isSuccess });
      return { identity: { ...query, refetch: identity.refetch }, roles };
    },
  };
});

import { invalidateMapOps } from "@/api/map-ops";
import { readMapAccess } from "@/api/map-ops-actions";
import { cancelPendingAdminLogout, isAdminLogoutPending } from "@/lib/admin-auth-events";
import { ADMIN_NAV_GROUPS } from "@/lib/admin-nav";
import { AdminShell, AdminShellFrame } from "./admin-shell";
import { ConfirmDialogProvider } from "./confirm-dialog";
import { ShellActionLabel } from "./shell-action-label";

// 레이아웃과 같은 순서로 확인 창 안에서 그린다.
const render = (ui: Parameters<typeof renderBare>[0]) =>
  renderBare(ui, { wrapper: ConfirmDialogProvider });

const STORAGE_KEY = "kor-travel-map:sidebar-collapsed";

const admin = {
  capabilities: new Set(["overview", "dagster", "datasets", "resources", "calls", "logs"]),
  topics: new Set<string>(), actions: new Set<string>(), revision: "admin",
};

beforeEach(() => {
  vi.mocked(readMapAccess).mockReset().mockResolvedValue(null);
  navigation.pathname = "/admin/features/dedup-reviews";
  navigation.query = "";
  identity.roles = ["viewer", "operator", "admin"];
  identity.body = undefined;
  identity.failed = false;
  identity.refetch = () => undefined;
  window.localStorage.clear();
});

afterEach(() => {
  cleanup();
  cancelPendingAdminLogout();
  vi.unstubAllGlobals();
});

it("상단 바 h1은 '영역 - 페이지' 한 줄이고 설명은 상단 바에 작게 둔다", () => {
  render(
    <AdminShellFrame>
      <AdminShell description="중복 후보를 검토합니다." title="중복 검토">
        <p>본문</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const heading = screen.getByRole("heading", { level: 1 });
  expect(heading.textContent).toBe("Feature 관리 - 중복 검토");
  expect(heading.getAttribute("title")).toBe("Feature 관리 - 중복 검토");
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);

  const header = heading.closest('[data-slot="admin-shell-header"]');
  if (!(header instanceof HTMLElement)) throw new Error("상단 바가 없다");
  const description = header.querySelector('[data-slot="admin-shell-description"]');
  expect(description?.textContent).toBe("중복 후보를 검토합니다.");
  // 앱 설명 문구("admin" 등)는 상단 바에 두지 않는다.
  expect(header.textContent).not.toContain("admin");

  const main = screen.getByRole("main");
  expect(main.id).toBe("main-content");
  expect(within(main).getByText("본문")).toBeTruthy();
});

it("section 오버라이드가 nav 유도 영역보다 우선하고, 홈은 '개요'다", () => {
  navigation.pathname = "/";
  const { rerender } = render(
    <AdminShellFrame>
      <AdminShell title="홈">
        <p>홈</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "개요 - 홈",
  );
  rerender(
    <AdminShellFrame>
      <AdminShell section="임시" title="홈">
        <p>홈</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "임시 - 홈",
  );
});

it("help와 actions는 상단 바 동작 영역에, meta는 본문 맨 위 한 줄에 둔다", () => {
  render(
    <AdminShellFrame>
      <AdminShell
        actions={
          <button type="button">
            <svg aria-hidden="true" data-icon="inline-start" />
            <ShellActionLabel>새로고침</ShellActionLabel>
          </button>
        }
        help="도움말 본문"
        meta={<span>저장소 /backups</span>}
        title="백업"
      >
        <p>본문</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const actions = document.querySelector('[data-slot="admin-shell-actions"]');
  if (!(actions instanceof HTMLElement)) throw new Error("동작 영역이 없다");
  expect(within(actions).getByRole("button", { name: "도움말: 백업" })).toBeTruthy();
  const refresh = within(actions).getByRole("button", { name: "새로고침" });
  // 좁은 폭에서 아이콘만 남기되 접근성 이름은 유지한다.
  expect(
    refresh.querySelector('[data-slot="shell-action-label"]')?.className,
  ).toContain("max-md:sr-only");

  const meta = document.querySelector('[data-slot="admin-shell-meta"]');
  expect(meta?.textContent).toBe("저장소 /backups");
  expect(screen.getByRole("main").contains(meta)).toBe(true);
});

it("상단 바 동작은 레이아웃이 아니라 페이지가 보는 QueryClient를 쓴다", () => {
  // 운영 화면은 `MapOpsSession`이 세션 전용 QueryClient를 둔다. 상단 바 동작(요청 생성 dialog)이
  // 레이아웃의 루트 캐시를 보면 본문 mutation의 무효화가 닿지 않는다.
  const root = new QueryClient();
  const session = new QueryClient();
  const seen: QueryClient[] = [];
  function Probe() {
    seen.push(useQueryClient());
    return <button type="button">요청 생성</button>;
  }
  render(
    <QueryClientProvider client={root}>
      <AdminShellFrame>
        <QueryClientProvider client={session}>
          <AdminShell actions={<Probe />} title="파이프라인">
            <p>본문</p>
          </AdminShell>
        </QueryClientProvider>
      </AdminShellFrame>
    </QueryClientProvider>,
  );
  const actions = document.querySelector('[data-slot="admin-shell-actions"]');
  if (!(actions instanceof HTMLElement)) throw new Error("동작 영역이 없다");
  expect(within(actions).getByRole("button", { name: "요청 생성" })).toBeTruthy();
  expect(seen.length).toBeGreaterThan(0);
  expect(seen.every((client) => client === session)).toBe(true);
});

it("관리자 확인 뒤 nav는 정본의 모든 링크를 표시하고 현재 경로를 aria-current로 표시한다", async () => {
  vi.mocked(readMapAccess).mockResolvedValue(admin);
  render(
    <AdminShellFrame>
      <AdminShell title="중복 검토">
        <p>본문</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const nav = screen.getByTestId("map-common-menu");
  expect(nav.querySelector('a[href="/ops/logs"]')).toBeNull();
  await within(nav).findByRole("link", { name: "로그·요청 타임라인" });
  const expected = ADMIN_NAV_GROUPS.flatMap(({ items }) => items.map(({ href }) => href));
  const links = within(nav).getAllByRole("link");
  expect(links.map((link) => link.getAttribute("href")).sort()).toEqual(expected.sort());
  const current = within(nav).getByRole("link", { name: "중복 검토" });
  expect(current.getAttribute("aria-current")).toBe("page");
  expect(current.getAttribute("href")).toBe("/admin/features/dedup-reviews");
});

it("rail 접힘은 기존 키와 '1'/'0' 형식을 유지한다", () => {
  window.localStorage.setItem(STORAGE_KEY, "0");
  render(
    <AdminShellFrame>
      <AdminShell title="중복 검토">
        <p>본문</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const rail = document.querySelector<HTMLElement>('[data-slot="admin-shell-rail"]')!;
  const brand = () => within(rail).getByRole("link", { name: "kor-travel-map" });
  expect(brand().dataset.slot).toBe("admin-brand-link");
  expect(rail.closest('[data-kt-surface="rail"]')?.getAttribute("data-kt-service")).toBe("map");
  expect(brand().getAttribute("href")).toBe("/");
  expect(brand().textContent).toBe("kor-travel-map");
  fireEvent.click(screen.getByRole("button", { name: "좌측 메뉴 접기" }));
  expect(window.localStorage.getItem(STORAGE_KEY)).toBe("1");
  expect(rail.getAttribute("data-collapsed")).toBe("true");
  const compact = within(rail).getByRole("link", { name: "ktm — kor-travel-map" });
  expect(compact.textContent).toBe("ktm");
  expect(compact.title).toBe("kor-travel-map");
  expect(compact.getAttribute("href")).toBe("/");
  const logout = within(rail).getByRole("button", { name: "로그아웃" });
  expect(logout.dataset.slot).toBe("admin-logout-button");
  expect(logout.title).toBe("로그아웃");
  fireEvent.click(screen.getByRole("button", { name: "좌측 메뉴 펼치기" }));
  expect(window.localStorage.getItem(STORAGE_KEY)).toBe("0");
});

it("로그아웃 대기 중 중복 요청을 막고 실패하면 Map의 이동 잠금을 풀어 재시도한다", async () => {
  const pending = Promise.withResolvers<Response>();
  const request = vi.fn().mockReturnValueOnce(pending.promise)
    .mockRejectedValueOnce(new Error("private network detail"));
  vi.stubGlobal("fetch", request);
  render(<AdminShellFrame>본문</AdminShellFrame>);
  const logout = screen.getByRole("button", { name: "로그아웃" });
  fireEvent.click(logout);
  expect(isAdminLogoutPending()).toBe(true);
  expect(logout.getAttribute("aria-busy")).toBe("true");
  fireEvent.click(logout);
  expect(request).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledWith("/api/auth/logout", {
    method: "POST", signal: expect.any(AbortSignal),
  });
  pending.resolve(new Response("private server detail", { status: 503 }));
  const message = "로그아웃하지 못했습니다. 다시 시도해 주세요.";
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(logout.getAttribute("aria-busy")).toBe("false");
  expect(isAdminLogoutPending()).toBe(false);
  fireEvent.click(logout);
  expect(screen.queryByRole("alert")).toBeNull();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(request).toHaveBeenCalledTimes(2);
  expect(isAdminLogoutPending()).toBe(false);
});

it("모바일 메뉴 버튼은 좌측 drawer를 열고 링크를 누르면 닫는다", () => {
  render(
    <AdminShellFrame>
      <AdminShell title="중복 검토">
        <p>본문</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const menuButton = document.querySelector(
    '[data-slot="admin-shell-menu-button"]',
  );
  if (!(menuButton instanceof HTMLElement)) throw new Error("메뉴 버튼이 없다");
  expect(menuButton.getAttribute("aria-label")).toBe("메뉴 열기");
  fireEvent.click(menuButton);
  const dialog = screen.getByRole("dialog", { name: "주요 메뉴" });
  expect(dialog.getAttribute("data-slot")).toBe("admin-shell-drawer");
  expect(dialog.closest('[data-kt-surface="rail"]')?.getAttribute("data-kt-service")).toBe("map");
  const brand = within(dialog).getByRole("link", { name: "kor-travel-map" });
  expect(brand.textContent).toBe("kor-travel-map");
  expect(brand.getAttribute("href")).toBe("/");
  expect(within(dialog).getByRole("button", { name: "로그아웃" }).dataset.slot)
    .toBe("admin-logout-button");
  const link = within(dialog).getByRole("link", { name: "이슈" });
  fireEvent.click(link, { button: 0 });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("셸은 레이아웃에 한 번 있고 페이지가 바뀌어도 같은 노드로 남는다(제목만 바뀐다)", () => {
  navigation.pathname = "/ops/logs";
  const { rerender } = render(
    <AdminShellFrame>
      <AdminShell title="운영 로그">
        <p>로그</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  const shell = screen.getByTestId("map-admin-shell");
  const main = screen.getByRole("main");
  navigation.pathname = "/ops/consistency";
  rerender(
    <AdminShellFrame>
      <AdminShell key="/ops/consistency" title="정합성 점검">
        <p>정합성</p>
      </AdminShell>
    </AdminShellFrame>,
  );
  expect(screen.getByTestId("map-admin-shell")).toBe(shell);
  expect(screen.getByRole("main")).toBe(main);
  expect(within(main).getByText("정합성")).toBeTruthy();
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
    "지도 데이터 - 정합성 점검",
  );
  expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
});

it("로그인 화면은 셸 없이 그린다", () => {
  navigation.pathname = "/login";
  render(
    <AdminShellFrame>
      <p>로그인 폼</p>
    </AdminShellFrame>,
  );
  expect(screen.getByText("로그인 폼")).toBeTruthy();
  expect(screen.queryByTestId("map-admin-shell")).toBeNull();
  expect(screen.queryByRole("main")).toBeNull();
});

it.each([
  ["/ops/resources", "", "자원·실시간 지표"],
  ["/ops/logs", "", "로그·요청 타임라인"],
  ["/ops/logs", "tab=api", "API 호출"],
  ["/ops/logs/calls/1", "", "API 호출"],
  ["/ops/logs/request/1", "", "로그·요청 타임라인"],
  ["/ops/pipeline", "tab=schedules", "스케줄·센서"],
  ["/ops/pipeline", "schedule=foo", "스케줄·센서"],
])("운영 메뉴 %s?%s는 한 항목만 선택한다", async (pathname, query, label) => {
  vi.mocked(readMapAccess).mockResolvedValue(admin);
  Object.assign(navigation, { pathname, query });
  render(<AdminShellFrame>검사</AdminShellFrame>);
  const nav = screen.getByRole("navigation", { name: "주요 메뉴" });
  await within(nav).findByRole("link", { name: label });
  expect(nav.querySelectorAll('[aria-current="page"]')).toHaveLength(1);
  expect(within(nav).getByRole("link", { name: label }).getAttribute("aria-current")).toBe("page");
});

it("운영 권한을 회수하면 앱 확장을 유지하고 재확인한 링크만 다시 표시한다", async () => {
  vi.mocked(readMapAccess).mockResolvedValueOnce(admin)
    .mockResolvedValueOnce({ ...admin, revision: "reader", capabilities: new Set(["calls"]) });
  render(<AdminShellFrame>검사</AdminShellFrame>);
  const nav = screen.getByTestId("map-common-menu");
  await within(nav).findByRole("link", { name: "로그·요청 타임라인" });
  act(() => invalidateMapOps());
  expect(nav.querySelector('a[href="/ops/logs"]')).toBeNull();
  expect(nav.querySelector('a[href="/ops/pipeline"]')).toBeTruthy();
  fireEvent.focus(window);
  await within(nav).findByRole("link", { name: "API 호출" });
  expect(nav.querySelector('a[href="/ops/logs"]')).toBeNull();
});

it("rail은 브랜드 색 면이고 하단에 계정과 권한 라벨을 보인다", () => {
  identity.roles = ["viewer", "operator"];
  render(<AdminShellFrame>본문</AdminShellFrame>);
  const rail = document.querySelector('[data-slot="admin-shell-rail"]');
  expect(rail?.getAttribute("data-tone")).toBe("brand");
  expect(rail?.getAttribute("data-kt-surface")).toBe("rail");
  const who = screen.getByTestId("map-admin-identity");
  expect(who.textContent).toContain("map-admin");
  expect(who.textContent).toContain("조회자, 운영자");
  expect(who.textContent).not.toContain("operator");
});

it("identity 응답에 roles가 없으면 던지지 않고 권한 확인 불가와 다시 시도 안내를 보인다(AC-17)", () => {
  const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
  const refetch = vi.fn();
  identity.body = { actor: "map-admin" };
  identity.refetch = refetch;
  render(<AdminShellFrame><p>본문</p></AdminShellFrame>);
  expect(screen.getByText("본문")).toBeTruthy();
  const who = screen.getByTestId("map-admin-identity");
  expect(who.textContent).toContain("권한 확인 불가");
  expect(who.textContent).not.toMatch(/조회자|운영자/);
  const notice = screen.getByTestId("map-admin-roles-notice");
  expect(notice.getAttribute("role")).toBe("alert");
  fireEvent.click(within(notice).getByRole("button", { name: "다시 시도" }));
  expect(refetch).toHaveBeenCalledTimes(1);
  warn.mockRestore();
});

it("identity 요청이 실패하면 관리자로 가정하지 않고 안내 없이 권한 확인 불가로 보인다", () => {
  identity.failed = true;
  render(<AdminShellFrame><p>본문</p></AdminShellFrame>);
  const who = screen.getByTestId("map-admin-identity");
  expect(who.textContent).toContain("권한 확인 불가");
  // 이름이 없으면 공용 기본 이름("관리자 계정")이 보인다 — 역할 라벨(조회자·운영자·관리자 목록)은 없다.
  expect(who.textContent).not.toMatch(/조회자|운영자|관리자(?! 계정)/);
  expect(screen.queryByTestId("map-admin-roles-notice")).toBeNull();
});

it("빈 roles는 서버가 말한 권한 없음이다 — 형식 오류 안내를 띄우지 않는다", () => {
  identity.roles = [];
  render(<AdminShellFrame><p>본문</p></AdminShellFrame>);
  expect(screen.getByTestId("map-admin-identity").textContent).toContain("권한 없음");
  expect(screen.queryByTestId("map-admin-roles-notice")).toBeNull();
});
