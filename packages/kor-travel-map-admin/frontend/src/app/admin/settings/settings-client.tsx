"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { hasAdminRole } from "@kor-travel/ui/admin-identity";
import { ExternalKeysScreen } from "@kor-travel/ui/public-api-keys";
import { AdminPasswordSection, SettingsWorkspace, AuthEventSection, SettingsBoundary, useSettingsSessionGuard } from "@kor-travel/ui/settings";
import { RefreshCwIcon } from "lucide-react";
import { useMemo, useState } from "react";

import { failureMessage } from "@/api/error-message";
import {
  changePublicApiKey,
  issuePublicApiKey,
  readPublicApiKeyUsage,
  revokePublicApiKey,
  toAuthEventRow,
  useAdminAuthEvents,
  useAdminSettings,
  useMapAdminRoles,
  usePublicApiKeys,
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
  // 세션이 없는데 확인도 끝났으면 권한을 확인하지 못한 것이다.
  const unavailable = sessionKey === null && !checking && !identity.isFetching;
  return { identity, guard, sessionKey, isAdmin, unavailable };
}

function settingsDescription(audit: boolean, isAdmin: boolean) {
  if (audit) return "관리 화면 로그인·로그아웃 기록";
  return isAdmin
    ? "계정과 비밀번호, 외부 서비스 키, 외부에 발급한 키를 관리합니다."
    : "내 비밀번호를 바꾸고 외부 서비스 키와 외부에 발급한 키의 상태를 확인합니다.";
}

/**
 * 설정 화면 — 공용 구역(외부에 발급한 키·로그인 기록)에 Map 응답 봉투·멱등 키 어댑터를 주입한다.
 * 쓰기 권한은 `GET /v1/admin/me`의 역할(관리자)로 판단하고, API도 같은 등급으로
 * 다시 막는다(키 발급·폐기와 로그인 기록 열람은 관리자 전용).
 */
export function AdminSettingsClient({ title, view }: { title: string; view?: "audit" | "credentials" }) {
  const { identity, guard, sessionKey, isAdmin, unavailable } = useSettingsAccess();
  const apiKeys = usePublicApiKeys(view === "audit" ? null : sessionKey);
  const settings = useAdminSettings(view === "audit" ? null : sessionKey);
  const authEvents = useAdminAuthEvents(view !== "credentials" && isAdmin ? sessionKey : null);
  const isCurrentAdmin = () => isAdmin && guard.isCurrent();
  function requireCurrentAdmin() {
    if (!isCurrentAdmin()) throw new Error("관리자 세션을 다시 확인하세요.");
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
            <OwnPassword guard={guard} isAdmin={isAdmin} sessionKey={sessionKey} />
            <PublicApiKeySection
              key={sessionKey}
              apiKeys={apiKeys}
              canEdit={isAdmin}
              isCurrentAdmin={isCurrentAdmin}
              requireCurrentAdmin={requireCurrentAdmin}
              unavailable={unavailable}
              onRetry={refresh}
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

function OwnPassword({ guard, isAdmin, sessionKey }: {
  guard: ReturnType<typeof useSettingsAccess>["guard"];
  isAdmin: boolean;
  sessionKey: string | null;
}) {
  // 관리자의 비밀번호는 위의 계정 구역(`AccountsPanel`)에서 바꾼다.
  if (!sessionKey || isAdmin) return null;
  return (
    <div onSubmitCapture={guard.guardPasswordSubmit}>
      <AdminPasswordSection
        sessionKey={sessionKey}
        title="내 비밀번호"
        description="바꾸면 다른 기기에서는 로그아웃됩니다."
      />
    </div>
  );
}

function PublicApiKeySection({ apiKeys, canEdit, isCurrentAdmin, requireCurrentAdmin, unavailable, onRetry }: {
  apiKeys: ReturnType<typeof usePublicApiKeys>;
  canEdit: boolean;
  isCurrentAdmin: () => boolean;
  requireCurrentAdmin: () => void;
  unavailable: boolean;
  onRetry: () => void;
}) {
  // 요청하는 동안 세션이 바뀌었으면 결과(발급한 키의 원문)를 화면에 넘기지 않는다.
  async function asAdmin<T>(request: () => Promise<T>) {
    requireCurrentAdmin();
    const result = await request();
    requireCurrentAdmin();
    return result;
  }
  const failed = unavailable || apiKeys.isError;
  return (
    <ExternalKeysScreen
      canEdit={canEdit}
      error={failed ? failureMessage("발급한 키의 목록을 불러오지 못했습니다.", apiKeys.error) : null}
      // 사이트를 기록하기 전에 발급한 Map 키도 헤더로만 받는다.
      keys={apiKeys.data?.data.items.map((key) => key.sites === null ? { ...key, sites: [] } : key)}
      loading={!failed && !apiKeys.data}
      loadUsage={readPublicApiKeyUsage}
      onChange={(id, changes) => asAdmin(() => changePublicApiKey(id, changes))}
      onIssue={(input) => asAdmin(() => issuePublicApiKey(input))}
      onRefresh={() => (isCurrentAdmin() ? apiKeys.refetch() : undefined)}
      onRetry={onRetry}
      onRevoke={(id) => asAdmin(() => revokePublicApiKey(id))}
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
      deniedMessage={identity.isError ? failureMessage("관리 권한을 확인하지 못했습니다.", identity.error) : "로그인 기록은 관리자만 볼 수 있습니다."}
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
      errorMessage={failureMessage("로그인 기록을 불러오지 못했습니다.", authEvents.error)}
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
