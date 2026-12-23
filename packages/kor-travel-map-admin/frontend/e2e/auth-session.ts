import { expect, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

import { SESSION_COOKIE_NAME } from "../src/lib/session-cookie";

/** 대상 UI에 로그인하고 후속 project가 사용할 browser storage state를 저장한다. */
export async function authenticateAdmin(
  page: Page,
  storageState: string,
): Promise<void> {
  const password = process.env.E2E_ADMIN_PASSWORD;
  const username = process.env.E2E_ADMIN_USERNAME ?? "admin";
  const storageStateDirectory = path.dirname(storageState);
  const createdStorageStateDirectory = fs.mkdirSync(storageStateDirectory, {
    mode: 0o700,
    recursive: true,
  });
  if (createdStorageStateDirectory !== undefined) {
    fs.chmodSync(storageStateDirectory, 0o700);
  }

  if (!password) {
    await page.context().storageState({ path: storageState });
    fs.chmodSync(storageState, 0o600);
    return;
  }

  // 로그인하지 않은 화면 요청은 로그인 화면으로 간다. 검사 파일을 빌드가 찾지 못하면 여기서 드러난다.
  await page.goto("/ops/pipeline");
  await expect(page).toHaveURL((url) => url.pathname === "/login");
  const loginStatus = await page.evaluate(
    async ({ password, username }) => {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ username, password, next: "/" }),
      });
      return response.status;
    },
    { password, username },
  );
  expect(loginStatus).toBe(200);
  await expect(page).toHaveURL((url) => url.pathname === "/login");

  // SameSite=Strict cookie는 storageState를 처음 적용한 top-level navigation에서
  // 보류될 수 있다. 테스트 browser state만 Lax로 완화하고 실제 cookie 정책은 유지한다.
  const state = await page.context().storageState();
  expect(
    state.cookies.some(
      (cookie) => cookie.name === SESSION_COOKIE_NAME && cookie.value.length > 0,
    ),
  ).toBe(true);
  for (const cookie of state.cookies) {
    if (cookie.sameSite === "Strict") {
      cookie.sameSite = "Lax";
    }
  }
  fs.writeFileSync(storageState, JSON.stringify(state, null, 2), {
    mode: 0o600,
  });
  fs.chmodSync(storageState, 0o600);
}
