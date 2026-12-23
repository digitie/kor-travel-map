import { expect, test, type Page } from "@playwright/test";

type BrowserFetchResult<T> = {
  body: T | null;
  status: number;
  text: string;
};

type PublicApiKeyRecord = {
  id: string;
  key_hint: string;
  status: "active" | "expired" | "revoked";
  label?: string | null;
};

type PublicApiKeyListResponse = {
  data: { items: PublicApiKeyRecord[] };
};

type PublicApiKeyCreateResponse = {
  data: {
    item: PublicApiKeyRecord;
    api_key: string;
  };
};

type AdminAuthEventResponse = {
  data: {
    item: {
      auth_event_id: string;
      reason?: string | null;
      request_id?: string | null;
    };
  };
};

const T = { timeout: 15_000 } as const;
const FLOW_TIMEOUT = 60_000;
const EXECUTE_SETTINGS_WRITE =
  process.env.E2E_ADMIN_WRITE === "1" || process.env.E2E_SETTINGS_WRITE === "1";

test.describe.configure({ mode: "serial" });
test.use({ screenshot: "off", trace: "off" });

async function browserFetch<TBody>(
  page: Page,
  path: string,
  options: { body?: unknown; method?: "GET" | "POST" } = {},
): Promise<BrowserFetchResult<TBody>> {
  return page.evaluate(
    async ({ body, method, path }) => {
      const response = await fetch(`/api/proxy${path}`, {
        method,
        headers: {
          Accept: "application/json",
          ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        },
        credentials: "same-origin",
        cache: "no-store",
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      });
      const text = await response.text();
      let parsed: unknown = null;
      try {
        parsed = text.length > 0 ? JSON.parse(text) : null;
      } catch {
        parsed = null;
      }
      return { body: parsed as TBody | null, status: response.status, text };
    },
    {
      body: options.body,
      method: options.method ?? "GET",
      path,
    },
  );
}

async function expectSettingsReady(page: Page): Promise<void> {
  await expect(
    page.getByRole("heading", { level: 1, name: "설정" }),
  ).toBeVisible(T);
  await expect(
    page.getByRole("heading", { level: 2, name: "외부에 발급한 키" }),
  ).toBeVisible(T);
  await expect(
    page.getByRole("heading", { level: 2, name: "로그인 기록" }),
  ).toBeVisible(T);
}

async function listPublicApiKeys(
  page: Page,
  pageSize = 200,
): Promise<PublicApiKeyRecord[]> {
  const response = await browserFetch<PublicApiKeyListResponse>(
    page,
    `/v1/admin/public-api-keys?page_size=${pageSize}`,
  );
  expect(response.status).toBe(200);
  return response.body?.data.items ?? [];
}

async function revokePublicApiKey(
  page: Page,
  publicApiKeyId: string,
): Promise<void> {
  const response = await browserFetch(
    page,
    `/v1/admin/public-api-keys/${encodeURIComponent(publicApiKeyId)}/revoke`,
    { body: {}, method: "POST" },
  );
  expect([200, 404]).toContain(response.status);
}

async function revokeActivePublicApiKeysByLabel(
  page: Page,
  label: string,
): Promise<void> {
  const items = await listPublicApiKeys(page);
  for (const item of items) {
    if (item.label === label && item.status !== "revoked") {
      await revokePublicApiKey(page, item.id);
    }
  }
}

test.describe("/admin/settings live write", () => {
  test("settings page loads key and audit sections", async ({ page }) => {
    await page.goto("/admin/settings");
    await expectSettingsReady(page);
    // 공용 구역은 행이 없으면 표 대신 빈 안내를 그린다 — 두 구역이 로딩·오류가 아닌 상태인지만 본다.
    const keyPanel = page.locator('[data-slot="external-keys"]');
    await expect(
      keyPanel.getByRole("button", { name: /키 사용량$/ }).or(keyPanel.getByText("발급한 키가 없습니다.")).first(),
    ).toBeVisible(T);
    await expect(page.locator('[data-slot="auth-event-table"]')).toHaveAttribute(
      "data-state",
      /^(ready|empty)$/,
      T,
    );
  });

  test("UI creates a public API key, API sees it, then UI/API see revoke", async ({
    page,
  }) => {
    test.skip(
      !EXECUTE_SETTINGS_WRITE,
      "E2E_SETTINGS_WRITE=1 또는 E2E_ADMIN_WRITE=1일 때만 실제 public API key write flow를 실행",
    );
    const runId = `live-settings-${Date.now()}-${Math.random()
      .toString(36)
      .slice(2, 8)}`;
    const label = `e2e ${runId}`;
    let createdId: string | null = null;

    await page.goto("/admin/settings");
    await expectSettingsReady(page);
    await page.addStyleTag({
      content: '[data-slot="external-key-value"] { visibility: hidden !important; }',
    });

    try {
      const createResponsePromise = page.waitForResponse(
        (response) =>
          response.request().method() === "POST" &&
          new URL(response.url()).pathname.endsWith(
            "/api/proxy/v1/admin/public-api-keys",
          ),
        { timeout: FLOW_TIMEOUT },
      );
      await page.getByRole("button", { name: "키 발급", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "키 발급" });
      await dialog.getByLabel("이름").fill(label);
      await dialog.getByRole("button", { name: "발급", exact: true }).click();
      const createResponse = await createResponsePromise;
      expect(createResponse.status()).toBe(200);
      const created =
        (await createResponse.json()) as PublicApiKeyCreateResponse;
      createdId = created.data.item.id;
      expect(created.data.item.label).toBe(label);
      expect(created.data.item.status).toBe("active");
      expect(created.data.item.key_hint.length).toBeGreaterThanOrEqual(6);

      const issued = page.getByRole("dialog", { name: "키를 발급했습니다" });
      await issued.getByRole("button", { name: "닫기" }).last().click();
      await expect(issued).toHaveCount(0);
      let items = await listPublicApiKeys(page);
      expect(items.some((item) => item.id === createdId)).toBe(
        true,
      );

      const row = page
        .locator('[data-slot="external-keys"]')
        .locator("tr, li")
        .filter({ hasText: label })
        .filter({ visible: true });
      await expect(row).toContainText("헤더", T);
      const revokeResponsePromise = page.waitForResponse(
        (response) =>
          response.request().method() === "POST" &&
          new URL(response.url()).pathname.endsWith(
            `/api/proxy/v1/admin/public-api-keys/${createdId}/revoke`,
          ),
        { timeout: FLOW_TIMEOUT },
      );
      // 공용 패널은 폐기 전에 확인창을 띄운다.
      await row.getByRole("button", { name: `${label} 키 폐기` }).click();
      await page.getByRole("alertdialog").getByRole("button", { name: "폐기", exact: true }).click();
      const revokeResponse = await revokeResponsePromise;
      expect(revokeResponse.status()).toBe(200);
      await expect(row).toContainText("폐기됨", T);
      // 폐기 버튼이 사라진 뒤에도 포커스가 body로 빠지지 않고 결과 안내에 남아야 한다(목록 새로 받기가
      // 300ms보다 늦어도 — 어댑터가 목록을 다시 받은 뒤에 폐기를 끝낸다).
      await expect(page.getByText(`‘${label}’ 키를 폐기했습니다.`)).toBeVisible(T);
      await page.waitForTimeout(500);
      expect(
        await page.evaluate(
          () =>
            document.activeElement !== null &&
            document.activeElement !== document.body,
        ),
      ).toBe(true);

      items = await listPublicApiKeys(page);
      expect(
        items.find((item) => item.id === createdId)?.status,
      ).toBe("revoked");
    } finally {
      if (createdId) {
        await revokePublicApiKey(page, createdId);
      }
      await revokeActivePublicApiKeysByLabel(page, label);
    }
  });

  test("API-created auth audit event appears in Settings UI", async ({ page }) => {
    test.skip(
      !EXECUTE_SETTINGS_WRITE,
      "E2E_SETTINGS_WRITE=1 또는 E2E_ADMIN_WRITE=1일 때만 삭제 불가 audit event write flow를 실행",
    );
    const requestId = `live-settings-audit-${Date.now()}-${Math.random()
      .toString(36)
      .slice(2, 8)}`;
    const reason = `e2e-settings-audit-${requestId.slice(-8)}`;

    await page.goto("/admin/settings");
    await expectSettingsReady(page);

    const response = await browserFetch<AdminAuthEventResponse>(
      page,
      "/v1/admin/auth-events",
      {
        body: {
          attempted_username: "e2e-admin",
          event_type: "login",
          outcome: "denied",
          reason,
          request_id: requestId,
        },
        method: "POST",
      },
    );
    expect(response.status).toBe(200);
    expect(response.body?.data.item.reason).toBe(reason);

    await page.getByRole("button", { name: "새로고침" }).click();
    await expect(page.getByRole("row", { name: new RegExp(reason) })).toBeVisible(
      T,
    );
  });
});
