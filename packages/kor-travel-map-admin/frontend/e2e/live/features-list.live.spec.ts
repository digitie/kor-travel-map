import { test, expect } from "@playwright/test";
import * as F from "./_fixtures";

// LIVE (non-mock) e2e for /admin/features against prod 실데이터(1.09M features).
// Read-only only: page.goto, read assertions, and clicks restricted to nav links,
// filter chips/selects (kind/3축/sort/page-size/order), pagination 다음/이전,
// and typing into the GET-only search box. No state mutation/refresh/submit/POST.
//
// Selectors/headings/route are reused verbatim from the mocked depth spec
// (e2e/features-list.spec.ts) and admin-features-client.tsx:
//   route                 /admin/features
//   h1 heading            "Feature 목록"
//   nav link              getByRole("link", { name: "Feature 목록" })
//   search input          getByRole("searchbox", { name: "검색", exact: true })
//   kind select           getByRole("combobox", { name: "종류", exact: true })     all + FEATURE_KINDS
//   state selects         getByRole("combobox", { name: "수명" | "공개" | "품질" })
//   has issue select      getByRole("combobox", { name: "이슈", exact: true })        all/yes/no
//   sort select           getByRole("combobox", { name: "정렬", exact: true })
//   page size select      getByRole("combobox", { name: "페이지 크기", exact: true })
//   order buttons         getByRole("button", { name: "asc" | "desc" })
//   pagination buttons    getByRole("button", { name: "다음" | "첫 페이지" })
//   table container       getByRole("table") (DataTable)
//
// 1.09M rows => the default list always has rows, but filtered/searched queries
// can be empty, so we assert the table container is visible (loose), never exact
// row text or counts.

const ROUTE = "/admin/features";
const HEADING = "Feature 목록";
const READY = { timeout: 15000 } as const;

const LIFECYCLE_STATES = ["active", "retired"] as const;
const PUBLICATION_STATES = ["draft", "published", "suppressed"] as const;
const QUALITY_STATES = ["valid", "quarantined"] as const;
const STATE_TUPLES = [
  ["active", "draft", "valid"],
  ["active", "draft", "quarantined"],
  ["active", "published", "valid"],
  ["active", "published", "quarantined"],
  ["active", "suppressed", "valid"],
  ["active", "suppressed", "quarantined"],
  ["retired", "suppressed", "valid"],
  ["retired", "suppressed", "quarantined"],
] as const;
// Sort fields available in the "정렬" select.
const SORT_FIELDS = [
  "name",
  "updated_at",
  "created_at",
  "kind",
  "provider",
  "issue_count",
] as const;
const ORDERS = ["asc", "desc"] as const;
const ORDER_LABELS = { asc: "오름차순", desc: "내림차순" } as const;
const HAS_ISSUE = ["all", "yes", "no"] as const;
const VIEWPORTS = [
  { name: "desktop-1280", width: 1280, height: 800 },
  { name: "tablet-768", width: 768, height: 1024 },
  { name: "mobile-390", width: 390, height: 844 },
] as const;

// Cross-dimension fixture slices (capped so the file stays bounded even if a
// fixture array is unexpectedly large; minimum scenarios run even when empty).
const SEARCH = F.SEARCH_TERMS.slice(0, 16);
const CATEGORIES = F.CATEGORY_CODES.slice(0, 60);
// 2026-10-01 ADR-105: Map은 weather 기능(적재·API·UI)을 전부 걷어냈다. `F.KINDS`는
// kind **정의**라 weather를 남기지만, live 시나리오는 weather를 다루지 않는다.
const KINDS = F.KINDS.filter((kind) => kind !== "weather").slice(0, 7);
const PAGE_SIZES = F.PAGE_SIZES.slice(0, 4);

/** main heading + table container are the robust readiness landmarks. */
async function expectListReady(page: import("@playwright/test").Page) {
  await expect(
    page.getByRole("heading", { name: HEADING }),
  ).toBeVisible(READY);
  await expect(page.getByRole("table")).toBeVisible(READY);
}

test.describe("admin/features live — page load + landmarks", () => {
  test("page loads with heading and table container", async ({ page }) => {
    await page.goto(ROUTE);
    await expect(page).toHaveURL(/\/admin\/features$/, READY);
    await expectListReady(page);
  });

  test("control surface (search + selects + order buttons) visible", async ({
    page,
  }) => {
    await page.goto(ROUTE);
    await expectListReady(page);
    await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "종류", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "수명", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "공개", exact: true })).toBeVisible(
      READY,
    );
    await expect(page.getByRole("combobox", { name: "품질", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "이슈", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "정렬", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("combobox", { name: "페이지 크기", exact: true })).toBeVisible(READY);
    await expect(page.getByRole("button", { name: "오름차순" })).toBeVisible(READY);
    await expect(page.getByRole("button", { name: "내림차순" })).toBeVisible(READY);
  });

  test("pagination controls present (다음 / 첫 페이지)", async ({ page }) => {
    await page.goto(ROUTE);
    await expectListReady(page);
    await expect(page.getByRole("button", { name: "다음" })).toBeVisible(READY);
    await expect(
      page.getByRole("button", { name: "첫 페이지" }),
    ).toBeVisible(READY);
    // initial page: 첫 페이지 is disabled (cursor === null).
    await expect(
      page.getByRole("button", { name: "첫 페이지" }),
    ).toBeDisabled();
  });

  test("nav link to Feature 목록 keeps us on route", async ({ page }) => {
    await page.goto(ROUTE);
    await expectListReady(page);
    await page.getByRole("link", { name: "Feature 목록" }).first().click();
    await expect(page).toHaveURL(/\/admin\/features$/, READY);
    await expectListReady(page);
  });
});

test.describe("admin/features live — responsive viewports", () => {
  for (const vp of VIEWPORTS) {
    test(`loads at viewport ${vp.name} (${vp.width}x${vp.height})`, async ({
      page,
    }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expect(
        page.getByRole("heading", { name: HEADING }),
      ).toBeVisible(READY);
      await expect(page.getByRole("table")).toBeVisible(READY);
    });

    test(`search box reachable at viewport ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectListReady(page);
      await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — search terms (GET-only typing)", () => {
  for (const term of SEARCH) {
    test(`search "${term}" keeps table container visible`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      // typing into the search box only issues GET list requests (non-destructive).
      await page.getByRole("searchbox", { name: "검색", exact: true }).fill(term);
      // result may be empty for a term; assert the table container persists.
      await expect(page.getByRole("table")).toBeVisible(READY);
      await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toHaveValue(term);
    });
  }
});

test.describe("admin/features live — search × viewport", () => {
  for (const vp of VIEWPORTS) {
    for (const term of SEARCH.slice(0, 8)) {
      test(`search "${term}" at ${vp.name}`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("searchbox", { name: "검색", exact: true }).fill(term);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});

test.describe("admin/features live — kind filter chips", () => {
  for (const kind of KINDS) {
    test(`kind="${kind}" filter keeps container visible`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "종류", exact: true }).selectOption(kind);
      await expect(page.getByRole("combobox", { name: "종류", exact: true })).toHaveValue(kind);
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }

  test('kind="all" resets to full list', async ({ page }) => {
    await page.goto(ROUTE);
    await expectListReady(page);
    await page.getByRole("combobox", { name: "종류", exact: true }).selectOption("all");
    await expect(page.getByRole("combobox", { name: "종류", exact: true })).toHaveValue("all");
    await expect(page.getByRole("table")).toBeVisible(READY);
  });

  for (const vp of VIEWPORTS) {
    for (const kind of KINDS.slice(0, 4)) {
      test(`kind="${kind}" at ${vp.name}`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "종류", exact: true }).selectOption(kind);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});

test.describe("admin/features live — three-axis filters", () => {
  const axes = [
    ["수명", LIFECYCLE_STATES],
    ["공개", PUBLICATION_STATES],
    ["품질", QUALITY_STATES],
  ] as const;

  for (const [label, values] of axes) {
    for (const value of values) {
      test(`${label}="${value}" filter keeps container visible`, async ({
        page,
      }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: label, exact: true }).selectOption(value);
        await expect(page.getByRole("combobox", { name: label, exact: true })).toHaveValue(value);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }

  for (const vp of VIEWPORTS) {
    test(`retired/suppressed tuple at ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "수명", exact: true }).selectOption("retired");
      await page
        .getByRole("combobox", { name: "공개", exact: true })
        .selectOption("suppressed");
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — has-issue filter", () => {
  for (const issue of HAS_ISSUE) {
    test(`has issue="${issue}" keeps container visible`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "이슈", exact: true }).selectOption(issue);
      await expect(page.getByRole("combobox", { name: "이슈", exact: true })).toHaveValue(issue);
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — sort fields", () => {
  for (const sortField of SORT_FIELDS) {
    test(`sort="${sortField}" keeps container visible`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "정렬", exact: true }).selectOption(sortField);
      await expect(page.getByRole("combobox", { name: "정렬", exact: true })).toHaveValue(sortField);
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — sort × order", () => {
  for (const sortField of SORT_FIELDS) {
    for (const order of ORDERS) {
      test(`sort="${sortField}" order="${order}"`, async ({ page }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "정렬", exact: true }).selectOption(sortField);
        await expect(page.getByRole("combobox", { name: "정렬", exact: true })).toHaveValue(sortField);
        await page.getByRole("button", { name: ORDER_LABELS[order] }).click();
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});

test.describe("admin/features live — order toggle", () => {
  for (const order of ORDERS) {
    test(`order="${order}" toggle keeps container visible`, async ({
      page,
    }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("button", { name: ORDER_LABELS[order] }).click();
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — page sizes", () => {
  for (const size of PAGE_SIZES) {
    test(`page size=${size} keeps container visible`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption(String(size));
      await expect(page.getByRole("combobox", { name: "페이지 크기", exact: true })).toHaveValue(
        String(size),
      );
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }

  for (const vp of VIEWPORTS) {
    for (const size of PAGE_SIZES) {
      test(`page size=${size} at ${vp.name}`, async ({ page }) => {
        await page.setViewportSize({ width: vp.width, height: vp.height });
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption(String(size));
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});

test.describe("admin/features live — category as search query (GET)", () => {
  for (const code of CATEGORIES) {
    test(`category code "${code}" typed into search`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      // category has no dedicated control here; typing the code into the
      // GET-only search box exercises filtering without any mutation.
      await page.getByRole("searchbox", { name: "검색", exact: true }).fill(code);
      await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toHaveValue(code);
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — deeplink query params (read-only goto)", () => {
  for (const code of CATEGORIES.slice(0, 30)) {
    test(`deeplink ?q=<category ${code}> loads list`, async ({ page }) => {
      // unknown query params are ignored by the client but exercise the route
      // load path; the heading + table must still render.
      await page.goto(`${ROUTE}?q=${encodeURIComponent(code)}`);
      await expectListReady(page);
    });
  }

  for (const kind of KINDS) {
    test(`deeplink ?kind=${kind} loads list`, async ({ page }) => {
      await page.goto(`${ROUTE}?kind=${encodeURIComponent(kind)}`);
      await expectListReady(page);
    });
  }

  for (const [lifecycle, publication, quality] of STATE_TUPLES) {
    test(`three-axis deeplink ${lifecycle}/${publication}/${quality} loads list`, async ({ page }) => {
      const query = new URLSearchParams({
        lifecycle_state: lifecycle,
        publication_state: publication,
        quality_state: quality,
      });
      await page.goto(`${ROUTE}?${query.toString()}`);
      await expectListReady(page);
    });
  }
});

test.describe("admin/features live — pagination (다음 / 첫 페이지)", () => {
  test("advance via 다음 then return via 첫 페이지", async ({ page }) => {
    await page.goto(ROUTE);
    await expectListReady(page);
    const next = page.getByRole("button", { name: "다음" });
    const first = page.getByRole("button", { name: "첫 페이지" });
    // 1.09M rows => next_cursor exists, so 다음 is enabled.
    await expect(next).toBeEnabled(READY);
    await next.click();
    await expect(page.getByRole("table")).toBeVisible(READY);
    // after advancing, 첫 페이지 becomes enabled.
    await expect(first).toBeEnabled(READY);
    await first.click();
    await expect(page.getByRole("table")).toBeVisible(READY);
    await expect(first).toBeDisabled(READY);
  });

  for (const size of PAGE_SIZES) {
    test(`다음 advances at page size=${size}`, async ({ page }) => {
      await page.goto(ROUTE);
      await expectListReady(page);
      await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption(String(size));
      const next = page.getByRole("button", { name: "다음" });
      await expect(next).toBeEnabled(READY);
      await next.click();
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }

  for (const vp of VIEWPORTS) {
    test(`다음 advances at ${vp.name}`, async ({ page }) => {
      await page.setViewportSize({ width: vp.width, height: vp.height });
      await page.goto(ROUTE);
      await expectListReady(page);
      const next = page.getByRole("button", { name: "다음" });
      await expect(next).toBeEnabled(READY);
      await next.click();
      await expect(page.getByRole("table")).toBeVisible(READY);
    });
  }
});

test.describe("admin/features live — combined filter matrix", () => {
  for (const [lifecycle, publication, quality] of STATE_TUPLES) {
    for (const kind of KINDS.slice(0, 5)) {
      test(`${lifecycle}/${publication}/${quality} × kind="${kind}"`, async ({ page }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "수명", exact: true }).selectOption(lifecycle);
        await page
          .getByRole("combobox", { name: "공개", exact: true })
          .selectOption(publication);
        await page.getByRole("combobox", { name: "품질", exact: true }).selectOption(quality);
        await page.getByRole("combobox", { name: "종류", exact: true }).selectOption(kind);
        await expect(page.getByRole("combobox", { name: "수명", exact: true })).toHaveValue(
          lifecycle,
        );
        await expect(page.getByRole("combobox", { name: "공개", exact: true })).toHaveValue(
          publication,
        );
        await expect(page.getByRole("combobox", { name: "품질", exact: true })).toHaveValue(
          quality,
        );
        await expect(page.getByRole("combobox", { name: "종류", exact: true })).toHaveValue(kind);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }

  for (const sortField of SORT_FIELDS) {
    for (const size of PAGE_SIZES) {
      test(`sort="${sortField}" × page size=${size}`, async ({ page }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "정렬", exact: true }).selectOption(sortField);
        await page.getByRole("combobox", { name: "페이지 크기", exact: true }).selectOption(String(size));
        await expect(page.getByRole("combobox", { name: "정렬", exact: true })).toHaveValue(sortField);
        await expect(page.getByRole("combobox", { name: "페이지 크기", exact: true })).toHaveValue(
          String(size),
        );
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }

  for (const issue of HAS_ISSUE) {
    for (const order of ORDERS) {
      test(`has issue="${issue}" × order="${order}"`, async ({ page }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "이슈", exact: true }).selectOption(issue);
        await page.getByRole("button", { name: ORDER_LABELS[order] }).click();
        await expect(page.getByRole("combobox", { name: "이슈", exact: true })).toHaveValue(issue);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});

test.describe("admin/features live — search × kind matrix", () => {
  for (const term of SEARCH.slice(0, 10)) {
    for (const kind of KINDS.slice(0, 3)) {
      test(`search "${term}" × kind="${kind}"`, async ({ page }) => {
        await page.goto(ROUTE);
        await expectListReady(page);
        await page.getByRole("combobox", { name: "종류", exact: true }).selectOption(kind);
        await page.getByRole("searchbox", { name: "검색", exact: true }).fill(term);
        await expect(page.getByRole("searchbox", { name: "검색", exact: true })).toHaveValue(term);
        await expect(page.getByRole("combobox", { name: "종류", exact: true })).toHaveValue(kind);
        await expect(page.getByRole("table")).toBeVisible(READY);
      });
    }
  }
});
