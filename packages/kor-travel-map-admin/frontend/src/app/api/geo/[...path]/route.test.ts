import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

const { sessionStatus } = vi.hoisted(() => ({ sessionStatus: { value: "valid" } }));
vi.mock("@/lib/auth", () => ({
  requestHasSameOrigin: (request: Request) => request.headers.get("origin") !== "https://other.example.test",
  verifyAdminRequest: () => Promise.resolve({ status: sessionStatus.value }),
}));

const VALID_GEO_API_KEY = "G".repeat(32);

afterEach(() => {
  sessionStatus.value = "valid";
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("geo BFF session boundary", () => {
  it.each([
    ["invalid", 401],
    ["misconfigured", 503],
    ["unavailable", 503],
  ])("세션이 %s이면 %i로 닫고 Geo를 호출하지 않는다", async (status, expected) => {
    sessionStatus.value = status;
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/geocode?q=test", { method: "POST" }),
      { params: Promise.resolve({ path: ["v2", "geocode"] }) },
    );
    expect(response.status).toBe(expected);
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe("geo BFF credential boundary", () => {
  it("requires the server-only Geo key even when public aliases exist", async () => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", "");
    vi.stubEnv("KOR_TRAVEL_MAP_KOR_TRAVEL_GEO_API_KEY", "root-geo-key");
    vi.stubEnv("NEXT_PUBLIC_KOR_TRAVEL_GEO_API_KEY", "public-geo-key");
    vi.stubEnv("NEXT_PUBLIC_VWORLD_API_KEY", "vworld-provider-key");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/geocode?q=test", { method: "POST" }),
      { params: Promise.resolve({ path: ["v2", "geocode"] }) },
    );

    expect(response.status).toBe(503);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it.each([
    "   ",
    "x".repeat(31),
    "x".repeat(33),
    `${"x".repeat(31)}-`,
    `${"x".repeat(31)}\n`,
    `${VALID_GEO_API_KEY} `,
  ])(
    "rejects an invalid server-only Geo key before fetch",
    async (apiKey) => {
      vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", apiKey);
      const fetchSpy = vi.spyOn(globalThis, "fetch");
      const { POST } = await import("./route");

      const response = await POST(
        new NextRequest("http://127.0.0.1:12705/api/geo/v2/geocode?q=test", { method: "POST" }),
        { params: Promise.resolve({ path: ["v2", "geocode"] }) },
      );

      expect(response.status).toBe(503);
      await expect(response.json()).resolves.toMatchObject({
        code: "GEO_API_KEY_NOT_CONFIGURED",
      });
      expect(fetchSpy).not.toHaveBeenCalled();
    },
  );

  it("sends only the server-only Geo key in a header", async () => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    vi.stubEnv("NEXT_PUBLIC_KOR_TRAVEL_GEO_API_KEY", "public-geo-key");
    vi.stubEnv("NEXT_PUBLIC_VWORLD_API_KEY", "vworld-provider-key");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("{}", { status: 200 }));
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/geocode?q=test", { method: "POST" }),
      { params: Promise.resolve({ path: ["v2", "geocode"] }) },
    );

    expect(response.status).toBe(200);
    const target = new URL(String(fetchSpy.mock.calls[0]?.[0]));
    expect(target.searchParams.has("key")).toBe(false);
    const init = fetchSpy.mock.calls[0]?.[1];
    const headers = new Headers(init?.headers);
    expect(headers.get("X-KTG-API-Key")).toBe(VALID_GEO_API_KEY);
    expect(headers.get("X-KTG-API-Key")).not.toBe("public-geo-key");
    expect(headers.get("X-KTG-API-Key")).not.toBe("vworld-provider-key");
  });

  it("does not let a browser query override the server-only key", async () => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("{}", { status: 200 }));
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest(
        "http://127.0.0.1:12705/api/geo/v2/geocode?q=test&key=browser-key",
        { method: "POST" },
      ),
      { params: Promise.resolve({ path: ["v2", "geocode"] }) },
    );

    expect(response.status).toBe(200);
    const target = new URL(String(fetchSpy.mock.calls[0]?.[0]));
    expect(target.searchParams.has("key")).toBe(false);
    const headers = new Headers(fetchSpy.mock.calls[0]?.[1]?.headers);
    expect(headers.get("X-KTG-API-Key")).toBe(VALID_GEO_API_KEY);
  });

  it.each([
    ["v2"], ["v2", "geocode", "extra"], ["v2", "GEOCODE"], ["v2", ""], ["v2", "..", "admin"],
    ["v2/geocode/..", "admin"], ["v1", "geocode"], ["v2", "geocode?x=1"],
  ])("중계 경로를 확인한다 (%s/%s/%s)", async (...path) => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/geocode", { method: "POST" }),
      { params: Promise.resolve({ path: path.filter((segment) => segment !== undefined) }) },
    );

    expect(response.status).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("중계 요청을 확인한다", async () => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/search", {
        method: "POST",
        headers: { origin: "https://other.example.test" },
      }),
      { params: Promise.resolve({ path: ["v2", "search"] }) },
    );

    expect(response.status).toBe(403);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("route가 내보내는 메서드를 고정한다", async () => {
    expect(Object.keys(await import("./route"))).toEqual(["POST"]);
  });

  it.each([
    [401, { error: { code: "E0401" } }],
    [400, { error: { code: "E0100", field: "key" } }],
  ])(
    "fails closed when Geo rejects the configured key (%i)",
    async (status, payload) => {
      vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
      vi.spyOn(globalThis, "fetch").mockResolvedValue(
        Response.json(payload, { status }),
      );
      const { POST } = await import("./route");

      const response = await POST(
        new NextRequest("http://127.0.0.1:12705/api/geo/v2/reverse", {
          method: "POST",
          body: JSON.stringify({ lon: 127, lat: 37.5 }),
        }),
        { params: Promise.resolve({ path: ["v2", "reverse"] }) },
      );

      expect(response.status).toBe(503);
      await expect(response.json()).resolves.toEqual({
        detail: "kor-travel-geo가 Map UI 공개 API 키를 거부했습니다.",
        code: "GEO_API_KEY_REJECTED",
      });
    },
  );

  it("preserves a non-credential 400 response", async () => {
    vi.stubEnv("KOR_TRAVEL_GEO_API_KEY", VALID_GEO_API_KEY);
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      Response.json(
        { error: { code: "E0200", field: "lon" } },
        { status: 400 },
      ),
    );
    const { POST } = await import("./route");

    const response = await POST(
      new NextRequest("http://127.0.0.1:12705/api/geo/v2/reverse", {
        method: "POST",
        body: JSON.stringify({ lon: 999, lat: 37.5 }),
      }),
      { params: Promise.resolve({ path: ["v2", "reverse"] }) },
    );

    expect(response.status).toBe(400);
    await expect(response.json()).resolves.toEqual({
      error: { code: "E0200", field: "lon" },
    });
  });
});
