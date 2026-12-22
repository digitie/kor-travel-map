import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";
import { NextRequest } from "next/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const { verifyAdminRequest } = vi.hoisted(() => ({ verifyAdminRequest: vi.fn() }));
vi.mock("../src/lib/auth", async (original) => ({
  ...(await original<typeof import("../src/lib/auth")>()),
  verifyAdminRequest,
}));

import { config, middleware } from "../middleware";

const ORIGIN = "http://127.0.0.1:12705";
const EXTENSIONS = ["ico", "png", "jpg", "jpeg", "svg", "webp", "gif", "css", "js", "map"];
const matches = (path: string) =>
  unstable_doesMiddlewareMatch({ config, url: `${ORIGIN}${path}` });

describe("로그인 검사 범위", () => {
  beforeEach(() => {
    verifyAdminRequest.mockReset().mockResolvedValue({ status: "invalid" });
  });

  it("API는 세션이 없으면 401이다", async () => {
    for (const path of [
      "/api/geo/v2/geocode",
      "/api/proxy/v1/admin/me",
      ...EXTENSIONS.flatMap((extension) => [
        `/api/geo/v2/item.${extension}`,
        `/api/proxy/v1/item.${extension}`,
      ]),
    ]) {
      expect(matches(path), path).toBe(true);
      const response = await middleware(new NextRequest(`${ORIGIN}${path}`));
      expect(response.status, path).toBe(401);
      await expect(response.json()).resolves.toEqual({ error: "AUTH_REQUIRED" });
    }
  });

  it("화면은 세션이 없으면 로그인으로 보낸다", async () => {
    for (const path of ["/admin/features/item.png", "/features/item.js", "/maplibre-item.js"]) {
      expect(matches(path)).toBe(true);
      const response = await middleware(new NextRequest(`${ORIGIN}${path}`));
      expect(response.status).toBe(307);
      expect(new URL(response.headers.get("location") ?? "").pathname).toBe("/login");
    }
  });

  it("공개 정적 파일만 검사에서 뺀다", () => {
    for (const path of [
      "/_next/static/chunks/app.js",
      "/_next/image?url=%2Fa.png&w=64&q=75",
      "/favicon.ico",
      "/icon.svg",
      "/icon.svg?icon.0123abcd.svg",
      "/maplibre/maplibre-gl-worker.mjs",
    ]) {
      expect(matches(path)).toBe(false);
    }
  });

  it("탭 아이콘은 루트 파일만 검사에서 뺀다", async () => {
    for (const [path, status] of [
      ["/api/icon.svg", 401],
      ["/api/geo/icon.svg", 401],
      ["/admin/icon.svg", 307],
      ["/features/icon.svg", 307],
      ["/icon.svg/item", 307],
      ["/icon-svg", 307],
      ["/icon.svgx", 307],
    ] as const) {
      expect(matches(path), path).toBe(true);
      const response = await middleware(new NextRequest(`${ORIGIN}${path}`));
      expect(response.status, path).toBe(status);
    }
  });
});
