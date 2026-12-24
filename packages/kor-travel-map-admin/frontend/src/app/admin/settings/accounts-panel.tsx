"use client";

import { useAdminSettingsSession } from "@kor-travel/ui/settings";
import { AdminAccountsSection, type AdminRoleOption } from "@kor-travel/ui/settings-accounts";

import { useMapAdminRoles } from "@/api/adminSettings";
import { subscribeMapOps } from "@/api/map-ops";

/** API가 나눈 등급(`admin_roles.py`)을 그대로 적는다. `id`는 서버의 계정 권한과 같아야 한다. */
const ACCOUNT_ROLES: readonly AdminRoleOption[] = [
  { id: "admin", label: "관리자", description: "모든 화면. 계정, 설정, 키 변경과 삭제" },
  { id: "operator", label: "운영자", description: "조회, 수집, 검수, 작업 실행" },
];

/**
 * 관리자 계정 목록. 관리자에게만 보인다. 창에 돌아와도 열린 임시 비밀번호 창이 남도록 화면을 새로 만드는
 * `MapOpsSession` 밖에 둔다.
 */
export function AccountsPanel() {
  const { identity, roles } = useMapAdminRoles();
  const session = useAdminSettingsSession({
    actor: identity.data?.data?.actor,
    roles,
    loading: identity.isFetching,
    failed: identity.isError,
    refetch: identity.refetch,
    subscribe: subscribeMapOps,
  });
  if (!session.account?.isAdmin) return null;
  return (
    <div className="min-w-0 px-4 pt-4 md:px-6 md:pt-6">
      <AdminAccountsSection roles={ACCOUNT_ROLES} session={session} />
    </div>
  );
}
