"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { hasAdminRole } from "@kor-travel/ui/admin-identity";
import { AuthEventTable, PublicApiKeyPanel, SettingsSection } from "@kor-travel/ui/settings";
import { RefreshCwIcon } from "lucide-react";
import { useMemo } from "react";

import {
  toAuthEventRow,
  toPublicApiKeyRow,
  useAdminAuthEvents,
  useCreatePublicApiKeyMutation,
  useMapAdminRoles,
  usePublicApiKeys,
  useRevokePublicApiKeyMutation,
} from "@/api/adminSettings";
import { AdminShell } from "@/components/admin-shell";
import { ShellActionLabel } from "@/components/shell-action-label";
import { Button } from "@/components/ui/button";

/**
 * 설정 화면 — 공용 `@kor-travel/ui/settings` 구역(공개 API 키·로그인 기록)에 Map 응답 봉투·멱등 키
 * 어댑터를 주입한다. 쓰기 권한은 `GET /v1/admin/me`의 역할(관리자)로 판단하고, API도 같은 등급으로
 * 다시 막는다(키 발급·폐기와 로그인 기록 열람은 관리자 전용).
 */
export function AdminSettingsClient() {
  const { identity, roles } = useMapAdminRoles();
  // 역할을 확인하기 전에는 쓰기를 열지 않는다. `/v1/admin/me` 자체가 실패하면(옛 API 등) API의
  // 판정에 맡긴다 — 관리자가 아니면 API가 403으로 막는다. 성공 응답의 `roles`가 없거나 틀리면
  // 공용 parser가 역할 없음(최소 권한)으로 읽는다(AC-17 — 예전에는 여기서 화면이 던졌다).
  const isAdmin = identity.isSuccess ? hasAdminRole(roles, "admin") : identity.isError;
  const roleKnown = identity.isSuccess || identity.isError;
  const apiKeys = usePublicApiKeys();
  const authEvents = useAdminAuthEvents(roleKnown && isAdmin);
  const createKey = useCreatePublicApiKeyMutation();
  const revokeKey = useRevokePublicApiKeyMutation();
  const keyRows = useMemo(
    () => (apiKeys.data?.data.items ?? []).map(toPublicApiKeyRow),
    [apiKeys.data],
  );
  const eventRows = useMemo(
    () => (authEvents.data?.data.items ?? []).map(toAuthEventRow),
    [authEvents.data],
  );

  const refresh = () => {
    void apiKeys.refetch();
    if (isAdmin) void authEvents.refetch();
  };
  const refreshing = apiKeys.isFetching || authEvents.isFetching;

  return (
    <AdminShell
      title="설정"
      description="관리자 로그인 감사 기록과 VWorld 호환 public API key를 관리합니다."
      actions={
        <Button
          loading={refreshing}
          type="button"
          variant="outline"
          onClick={refresh}
        >
          <RefreshCwIcon data-icon="inline-start" />
          <ShellActionLabel>새로고침</ShellActionLabel>
        </Button>
      }
    >
      <div className="flex flex-col gap-6">
        {/* 생성 버튼 문구 "랜덤 생성"은 공용 기본값이다 — live e2e(settings-write)가 이 문구를 누른다. */}
        <PublicApiKeyPanel
          canEdit={isAdmin}
          error={apiKeys.isError ? true : undefined}
          keys={keyRows}
          labelPlaceholder="예: production-service"
          loading={apiKeys.isLoading}
          onCreate={async ({ label }) => {
            const result = await createKey.mutateAsync({ label: label || null });
            await apiKeys.refetch();
            return { key: result.data.key };
          }}
          onRetry={() => void apiKeys.refetch()}
          onRevoke={async (id) => {
            await revokeKey.mutateAsync(id);
            // 목록을 새로 받은 뒤에 끝내야 폐기 버튼이 사라진 다음 결과 안내로 포커스가 옮겨진다.
            await apiKeys.refetch();
          }}
        />
        <SettingsSection
          description="최근 로그인·로그아웃 시도와 결과입니다."
          title="로그인 감사"
        >
          {!roleKnown ? (
            <AuthEventTable loading rows={[]} />
          ) : isAdmin ? (
            <AuthEventTable
              error={authEvents.isError ? true : undefined}
              loading={authEvents.isLoading}
              rows={eventRows}
              onRetry={() => void authEvents.refetch()}
            />
          ) : (
            <p className="text-sm text-text-secondary">
              로그인 기록은 관리자만 볼 수 있습니다.
            </p>
          )}
        </SettingsSection>
      </div>
    </AdminShell>
  );
}
