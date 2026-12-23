import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";

import { AdminSettingsClient } from "./settings-client";

vi.mock("next/navigation", () => ({ usePathname: () => "/admin/settings" }));

function renderSettings(roles: string[], view?: "audit" | "credentials") {
  const client = new QueryClient();
  client.setQueryData(["admin-settings", "me"], { data: { actor: "map-admin", roles } });
  return renderToStaticMarkup(
    <QueryClientProvider client={client}>
      <AdminSettingsClient title="설정" view={view} />
    </QueryClientProvider>,
  );
}

it("관리자 비밀번호는 관리자 자격 증명 화면에서만 보인다", () => {
  const credentials = renderSettings(["admin"], "credentials");
  expect(credentials).toContain("관리자 비밀번호");
  expect(credentials).not.toContain('data-section="audit"');
  expect(renderSettings(["viewer"], "credentials")).not.toContain("관리자 비밀번호");
  const audit = renderSettings(["admin"], "audit");
  expect(audit).toContain('data-section="audit"');
  expect(audit).not.toContain('data-section="credentials"');
});

it("권한이 확인된 구역만 이동 대상으로 넘기고 조회자에게는 감사 제한을 알린다", () => {
  expect(renderSettings(["admin"]).match(/data-section="[^"]+"/g)).toEqual([
    'data-section="providers"', 'data-section="credentials"', 'data-section="audit"',
  ]);
  const viewer = renderSettings(["viewer"]);
  expect(viewer.match(/data-section="[^"]+"/g)).toEqual([
    'data-section="providers"', 'data-section="credentials"',
  ]);
  expect(viewer).toContain("로그인 기록은 관리자만 볼 수 있습니다.");
});
