import { describe, expect, it } from "vitest";

import { checkStaticPages, DYNAMIC_PAGES } from "../../../../scripts/check-static-pages.mjs";

const dynamic = Object.fromEntries([...DYNAMIC_PAGES].map((route) => [`${route}/page`, route]));
const appPaths = {
  ...dynamic,
  "/page": "/",
  "/admin/settings/page": "/admin/settings",
  "/features/[featureId]/page": "/features/[featureId]",
  "/api/build-info/route": "/api/build-info",
};

describe("정적 화면 검사", () => {
  it("정적 화면이 그대로면 통과한다. 주소에 값이 든 화면과 API는 보지 않는다", () => {
    expect(checkStaticPages(appPaths, { "/": {}, "/admin/settings": {} })).toEqual({
      checked: DYNAMIC_PAGES.size + 2,
      unexpected: [],
      stale: [],
    });
  });

  it("정적이던 화면이 요청 때 그려지면 이름을 알린다", () => {
    expect(checkStaticPages(appPaths, { "/": {} }).unexpected).toEqual(["/admin/settings"]);
  });

  it("동적 목록에 남은 정적 화면을 알린다", () => {
    const routes = { "/": {}, "/admin/settings": {}, "/ops/logs": {} };
    expect(checkStaticPages(appPaths, routes).stale).toEqual(["/ops/logs"]);
  });
});
