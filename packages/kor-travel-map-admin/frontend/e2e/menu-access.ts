import { expect, type Route } from "@playwright/test";

export const CAPABILITIES = "**/api/proxy/v1/ops/capabilities";

export function menuAccess(capabilities: string[]) {
  return async (route: Route) => {
    expect(route.request().method()).toBe("GET");
    await route.fulfill({
      json: {
        data: { ops_contract: 1, capabilities, topics: [], actions: [] },
        meta: { duration_ms: 1, request_id: "e2e-admin-shell" },
      },
    });
  };
}

export const fullMenuAccess = menuAccess([
  "live", "dagster", "failures", "resources", "overview", "datasets", "calls", "logs",
]);
