"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { hasAdminRole } from "@kor-travel/ui/admin-identity";
import { AdminPasswordSection, SettingsWorkspace, AuthEventSection, PublicApiKeyPanel, SettingsBoundary, useSettingsSessionGuard } from "@kor-travel/ui/settings";
import { RefreshCwIcon } from "lucide-react";
import { useMemo, useState } from "react";

import {
  toAuthEventRow,
  toPublicApiKeyRow,
  useAdminAuthEvents,
  useAdminSettings,
  useCreatePublicApiKeyMutation,
  useMapAdminRoles,
  usePublicApiKeys,
  useRevokePublicApiKeyMutation,
} from "@/api/adminSettings";
import { subscribeMapOps } from "@/api/map-ops";
import { AdminShell } from "@/components/admin-shell";
import { ShellActionLabel } from "@/components/shell-action-label";
import { Button } from "@/components/ui/button";

import { ProviderCredentialSection } from "./provider-credential-section";

function useSettingsAccess() {
  const { identity, roles } = useMapAdminRoles();
  const actor = identity.isSuccess ? identity.data?.data?.actor : null;
  const readyKey = typeof actor === "string" && actor.trim() ? JSON.stringify([actor, roles.roles]) : null;
  // 상위 MapOpsSession(clearOnFocus)이 검증 후 이 화면과 캐시를 새로 만든다.
  // 그 직전의 동기 제출과 이미 시작된 키 발급의 지연 완료도 막는다.
  const [checking, setChecking] = useState(false);
  const guard = useSettingsSessionGuard({
    sessionKey: readyKey,
    subscribe: subscribeMapOps,
    recheck: () => setChecking(true),
  });
  const sessionKey = checking || guard.expired ? null : readyKey;
  const isAdmin = !!sessionKey && hasAdminRole(roles, "admin");
  return { identity, guard, sessionKey, isAdmin };
}

function settingsDescription(audit: boolean, isAdmin: boolean) {
  if (audit) return "관리 화면 로그인·로그아웃 기록";
  return isAdmin
    ? "외부 서비스 키, 관리자 비밀번호, VWorld 호환 공개 API 키를 관리합니다."
    : "외부 서비스 키와 VWorld 호환 공개 API 키 상태를 확인합니다.";
}

/**
 * 설정 화면 — 공용 `@kor-travel/ui/settings` 구역(공개 API 키·로그인 기록)에 Map 응답 봉투·멱등 키
 * 어댑터를 주입한다. 쓰기 권한은 `GET /v1/admin/me`의 역할(관리자)로 판단하고, API도 같은 등급으로
 * 다시 막는다(키 발급·폐기와 로그인 기록 열람은 관리자 전용).
 */
export function AdminSettingsClient({ title, view }: { title: string; view?: "audit" | "credentials" }) {
  const { identity, guard, sessionKey, isAdmin } = useSettingsAccess();
  const apiKeys = usePublicApiKeys(view === "audit" ? null : sessionKey);
  const settings = useAdminSettings(view === "audit" ? null : sessionKey);
  const authEvents = useAdminAuthEvents(view !== "credentials" && isAdmin ? sessionKey : null);
  function requireCurrentAdmin() {
    if (!isAdmin || !guard.isCurrent()) throw new Error("관리자 세션을 다시 확인하세요.");
  }
  const refresh = () => {
    if (!sessionKey) void identity.refetch();
    else if (view !== "audit") {
      void apiKeys.refetch();
      void settings.refetch();
    }
    if (view !== "credentials" && isAdmin) void authEvents.refetch();
  };
  const refreshing = apiKeys.isFetching || settings.isFetching || authEvents.isFetching;

  return (
    <AdminShell
      title={title}
      description={settingsDescription(view === "audit", isAdmin)}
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
      <SettingsWorkspace sections={{
        providers: view !== "audit" && sessionKey && (
          <ProviderCredentialSection
            key={sessionKey}
            canEdit={isAdmin}
            requireCurrentAdmin={requireCurrentAdmin}
            sessionKey={sessionKey}
            settings={settings}
          />
        ),
        credentials: view !== "audit" && (
          <>
            {isAdmin ? (
              <div onSubmitCapture={guard.guardPasswordSubmit}>
                <AdminPasswordSection sessionKey={sessionKey} />
              </div>
            ) : null}
            <PublicApiKeySection
              key={sessionKey}
              apiKeys={apiKeys}
              canEdit={isAdmin}
              requireCurrentAdmin={requireCurrentAdmin}
            />
          </>
        ),
        audit: view !== "credentials" && isAdmin && (
          <LoginAudit sessionKey={sessionKey} authEvents={authEvents} />
        ),
      }}>
        {view !== "credentials" && !isAdmin ? (
          <AuditUnavailable identity={identity} sessionKey={sessionKey} />
        ) : null}
      </SettingsWorkspace>
    </AdminShell>
  );
}

function PublicApiKeySection({ apiKeys, canEdit, requireCurrentAdmin }: {
  apiKeys: ReturnType<typeof usePublicApiKeys>;
  canEdit: boolean;
  requireCurrentAdmin: () => void;
}) {
  const createKey = useCreatePublicApiKeyMutation();
  const revokeKey = useRevokePublicApiKeyMutation();
  const keyRows = useMemo(
    () => (apiKeys.data?.data.items ?? []).map(toPublicApiKeyRow),
    [apiKeys.data],
  );

  // 생성 버튼 문구 "랜덤 생성"은 공용 기본값이다 — live e2e(settings-write)가 이 문구를 누른다.
  return (
    <PublicApiKeyPanel
      canEdit={canEdit}
      error={apiKeys.isError ? true : undefined}
      keys={keyRows}
      labelPlaceholder="예: production-service"
      loading={apiKeys.isLoading}
      onCreate={async ({ label }) => {
        requireCurrentAdmin();
        const result = await createKey.mutateAsync({ label: label || null });
        requireCurrentAdmin();
        await apiKeys.refetch();
        requireCurrentAdmin();
        return { key: result.data.key };
      }}
      onRetry={() => void apiKeys.refetch()}
      onRevoke={async (id) => {
        requireCurrentAdmin();
        await revokeKey.mutateAsync(id);
        requireCurrentAdmin();
        // 목록을 새로 받은 뒤에 끝내야 폐기 버튼이 사라진 다음 결과 안내로 포커스가 옮겨진다.
        await apiKeys.refetch();
      }}
    />
  );
}

function AuditUnavailable({ identity, sessionKey }: {
  identity: ReturnType<typeof useSettingsAccess>["identity"];
  sessionKey: string | null;
}) {
  return (
    <SettingsBoundary
      sessionKey={sessionKey}
      state={identity.isPending ? "loading" : "denied"}
      loadingMessage="로그인 기록을 불러오는 중입니다."
      deniedMessage={identity.isError ? "관리 권한을 확인하지 못했습니다." : "로그인 기록은 관리자만 볼 수 있습니다."}
    />
  );
}

function LoginAudit({ sessionKey, authEvents }: {
  sessionKey: string | null;
  authEvents: ReturnType<typeof useAdminAuthEvents>;
}) {
  const eventRows = useMemo(
    () => (authEvents.data?.response.data.items ?? []).map(toAuthEventRow),
    [authEvents.data],
  );

  return (
    <SettingsBoundary
      sessionKey={sessionKey}
      state={authEvents.isError ? "error" : authEvents.isLoading ? "loading" : "ready"}
      loadingMessage="로그인 기록을 불러오는 중입니다."
      errorMessage="로그인 기록을 불러오지 못했습니다."
      onRetry={() => void authEvents.refetch()}
    >
      <AuthEventSection
        title="로그인 기록"
        description="최근 로그인·로그아웃 시도와 결과입니다."
        sessionKey={sessionKey}
        rowsSessionKey={authEvents.data?.sessionKey ?? null}
        rows={eventRows}
      />
    </SettingsBoundary>
  );
}
