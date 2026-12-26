"use client";

import { hasAdminRole } from "@kor-travel/ui/admin-identity";
import { ApiCheckSection, SettingsWorkspace } from "@kor-travel/ui/settings";
import { useMapAdminRoles } from "@/api/adminSettings";
import { responseErrorMessage } from "@/api/error-message";

import { AdminShell } from "@/components/admin-shell";

export function ApiTestClient() {
  const { identity, roles } = useMapAdminRoles();
  const actor = identity.isSuccess ? identity.data?.data?.actor : null;
  return (
    <AdminShell
      title="API 점검"
      description="지도 서버의 데이터베이스 연결 상태를 확인합니다."
    >
      {actor && roles.status !== "pending" && hasAdminRole(roles, "admin") ? (
        <SettingsWorkspace sections={{
          checks: (
            <ApiCheckSection
              title="연결 검사"
              sessionKey={JSON.stringify([actor, roles.roles])}
              checks={[{ id: "database", label: "지도 데이터베이스" }]}
              run={async (_id, signal) => {
                const response = await fetch("/api/proxy/v1/admin/api-checks/database", { method: "POST", signal });
                if (!response.ok) throw new Error(responseErrorMessage(response, await response.text()));
                return response.json();
              }}
            />
          ),
        }} />
      ) : <p role="status">{identity.isPending ? "권한 확인 중" : "관리자 권한이 필요합니다."}</p>}
    </AdminShell>
  );
}
