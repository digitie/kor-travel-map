// @vitest-environment jsdom
// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";

import PasswordPage from "@/app/password/page";

import { LoginForm } from "./login-form";

const LOGIN_CONTROL_SLOTS = ["login-username", "login-password", "login-submit"] as const;

function loginControlsDisabled(root: ParentNode): (boolean | undefined)[] {
  return LOGIN_CONTROL_SLOTS.map(
    (slot) => root.querySelector<HTMLInputElement | HTMLButtonElement>(`[data-slot="${slot}"]`)?.disabled,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("LoginForm", () => {
  it("공통 로그인 화면은 Map 테마와 관리자 기본값을 유지한다", () => {
    render(<LoginForm nextPath="/" />);
    const main = screen.getByRole("main");
    // `map-common-surface`를 함께 붙이면 `--border`와 `--kt-border`가 서로를 가리켜 테두리가 글자색이 된다.
    expect(main.matches("[data-kt-surface]:not(.map-common-surface)")).toBe(true);
    expect(main.contains(screen.getByTestId("map-common-login"))).toBe(true);
    expect(screen.getByRole("heading", { name: "관리자 로그인" })).toBeTruthy();
    expect(screen.getByText("kor-travel-map")).toBeTruthy();
    expect(screen.getByText("kor-travel-map · 내부 전용 콘솔")).toBeTruthy();
    expect(screen.getByDisplayValue("admin")).toBeTruthy();
    // 메뉴와 같은 색: 메뉴 자리와 단추 두 곳.
    const tinted = [...main.querySelectorAll('[data-kt-surface="rail"]')];
    expect(tinted.map((node) => node.getAttribute("data-kt-service"))).toEqual(["map", "map"]);
  });

  it("첫 비밀번호 화면도 메뉴와 같은 이름과 색을 쓴다", () => {
    render(<PasswordPage />);
    const brand = screen.getByText("kor-travel-map");
    expect(brand.dataset.slot).toBe("login-brand");
    expect(brand.closest('[data-kt-surface="rail"]')?.getAttribute("data-kt-service")).toBe("map");
  });

  it("로그인 실패 시 미확정 요청을 유지하고 성공 시에만 도메인 키를 지운다", async () => {
    const key = "kor-travel-map:idempotency:admin.feature.patch:frozen-submission";
    const other = "kor-travel-map:idempotency:other";
    const original = window.location.href;
    const historyLength = window.history.length;
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response("{}", { status: 401 }))
      .mockResolvedValueOnce(Response.json({ ok: true, next: "/#login-ok" }));
    vi.stubGlobal("fetch", fetchMock);
    sessionStorage.setItem(key, "pending");
    sessionStorage.setItem(other, "preserved");
    try {
      render(<LoginForm nextPath="/" />);
      const input = screen.getByLabelText("비밀번호") as HTMLInputElement;
      const form = screen.getByRole("button", { name: "로그인" }).closest("form")!;
      input.value = "synthetic-input";
      fireEvent.submit(form);
      await screen.findByText("아이디 또는 비밀번호가 올바르지 않습니다.");
      expect(sessionStorage.getItem(key)).toBe("pending");
      input.value = "retry-input";
      fireEvent.submit(form);
      await waitFor(() => expect(window.location.hash).toBe("#login-ok"));
      // jsdom의 location.replace를 덮어쓰지 않고 실제 해시 이동과 방문 기록을 확인한다.
      expect(window.history.length).toBe(historyLength);
      expect(sessionStorage.getItem(key)).toBeNull();
      expect(sessionStorage.getItem(other)).toBe("preserved");
    } finally {
      sessionStorage.removeItem(key);
      sessionStorage.removeItem(other);
      window.history.replaceState(null, "", original);
    }
  });

  it.each([
    [403, "허용되지 않은 요청입니다. 로그인 화면을 새로고침하세요."],
    [429, "로그인 시도가 너무 많습니다. 잠시 후 다시 시도해 주세요."],
    [503, "로그인 서비스를 사용할 수 없습니다. 잠시 후 다시 시도해 주세요."],
  ] as const)("BFF 오류 %i는 공통 안내만 표시한다", async (status, message) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(Response.json({ error: "private detail" }, { status })));
    render(<LoginForm nextPath="/" />);
    const input = screen.getByLabelText("비밀번호") as HTMLInputElement;
    input.value = "synthetic-input";
    fireEvent.submit(input.form!);
    await screen.findByText(message);
    expect(screen.queryByText(/private detail/)).toBeNull();
  });

  it("현재 입력값과 검증된 복귀 경로를 Map BFF에 제출한다", async () => {
    const fetchMock = vi.fn(async () => new Response("{}", { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);

    render(<LoginForm nextPath="//outside.invalid/admin" />);

    const passwordInput = screen.getByLabelText("비밀번호") as HTMLInputElement;
    passwordInput.value = "typed-secret";

    const button = screen.getByRole("button", { name: "로그인" });
    const form = button.closest("form");
    expect(form).not.toBeNull();
    fireEvent.submit(form as HTMLFormElement);

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/auth/login");
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({
      username: "admin",
      password: "typed-secret",
      next: "/",
    });
  });
});

it("네트워크 실패는 오류를 표시하고 비밀번호를 지워 다시 제출할 수 있다", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("private network detail")));
  render(<LoginForm nextPath="/" />);
  const input = screen.getByLabelText("비밀번호") as HTMLInputElement;
  input.value = "synthetic-input";
  fireEvent.submit(screen.getByRole("button", { name: "로그인" }).closest("form") as HTMLFormElement);
  await screen.findByText("로그인하지 못했습니다. 잠시 후 다시 시도해 주세요.");
  expect(input.value).toBe("");
  expect(screen.queryByText("private network detail")).toBeNull();
});

it("서버 HTML은 hydration 전 입력·제출을 막고 client mount 뒤에만 연다(@kor-travel/ui dev.9)", () => {
  const serverHtml = document.createElement("div");
  serverHtml.innerHTML = renderToString(<LoginForm nextPath="/" />);
  expect(loginControlsDisabled(serverHtml)).toEqual([true, true, true]);

  const { container } = render(<LoginForm nextPath="/" />);
  expect(loginControlsDisabled(container)).toEqual([false, false, false]);
});
