import { expect, type Locator, type Page } from "@playwright/test";

import type { AdminNavHref } from "../../src/lib/admin-nav";

/**
 * 운영 화면의 메뉴 링크를 정식 경로로 찾는다.
 *
 * `includeHidden`: rail은 `hidden lg:flex`라 768·390 폭에서 `display:none`이다. getByRole은
 * 기본으로 숨은 요소를 빼서 nav 자체를 못 찾는다(n150 live에서 30건 실패로 확인).
 */
export function adminNavLink(page: Page, href: AdminNavHref): Locator {
  return page
    .getByRole("navigation", { name: "주요 메뉴", includeHidden: true })
    .locator(`a[href=${JSON.stringify(href)}]`);
}

/**
 * 운영 메뉴의 링크, 화면 제목, 페이지 콘텐츠가 함께 있는지 확인한다.
 *
 * 좌측 rail은 `hidden lg:flex`라 태블릿·모바일 폭(768·390)에서는 보이지 않는다 — 링크는
 * 보이는지가 아니라 DOM에 있는지만 본다. 이름은 `aria-label`(= nav 정본 라벨)에서 읽는다:
 * 접힌 rail의 innerText는 "첫 글자 + sr-only 라벨"이라 화면 이름과 다르다. 라벨 값 자체는
 * `src/lib/admin-nav.test.ts`의 고정 snapshot이 잡는다.
 */
export async function expectAdminPageLoaded(
  page: Page,
  href: AdminNavHref,
  timeout = 15000,
): Promise<void> {
  const link = adminNavLink(page, href).first();
  await expect(link).toBeAttached({ timeout });
  const label = ((await link.getAttribute("aria-label", { timeout })) ?? "").trim();
  expect(label).not.toBe("");
  await expect(page.getByRole("heading", { level: 1, name: label })).toBeVisible({ timeout });
  await expect(page.locator('[data-slot="admin-shell-content"]').first()).toBeVisible({ timeout });
}

/**
 * 공용 pager(`components/pagination-bar.tsx`)의 버튼. 접근성 이름은 `<접두어> 첫 페이지`
 * 또는 `첫 페이지`라 접미 일치로 찾는다 — 화면마다 접두어(dedup 등)가 달라도 같은 계약을 본다.
 */
export function pagerButton(
  scope: Page | Locator,
  label: "첫 페이지" | "이전 페이지" | "다음 페이지" | "마지막 페이지",
): Locator {
  return scope.getByRole("button", { name: new RegExp(`(^|\\s)${label}$`) });
}

/** 공용 pager nav(`pagination`, `<접두어> pagination top|bottom`). */
export function pagerNavs(page: Page): Locator {
  return page.getByRole("navigation", { name: /(^|\s)pagination( top| bottom)?$/ });
}
