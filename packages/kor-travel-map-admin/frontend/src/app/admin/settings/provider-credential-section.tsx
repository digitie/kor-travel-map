"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { providerKeyField, SecretSettingsForm, SettingsBoundary, SettingsSection } from "@kor-travel/ui/settings";

import { failureMessage } from "@/api/error-message";
import {
  updateAdminSettings,
  type AdminSettingsUpdate,
  type useAdminSettings,
} from "@/api/adminSettings";
import { ApiClientError } from "@/api/client";

const TITLE = "외부 서비스 API 키";
const WRITES_CLOSED =
  "암호화 키(KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY)가 없어 키를 저장할 수 없습니다. 저장한 값이 없는 키는 환경 변수 값을 씁니다.";
/** 서버의 설명을 그대로 보일 오류. 설명에는 입력한 값이 없다. */
const SHOWN_ERRORS = new Set(["INVALID_PROVIDER_KEY", "PROVIDER_KEYS_BUSY", "SECRET_KEY_MISSING"]);

function errorMessage(error: unknown) {
  return error instanceof ApiClientError && SHOWN_ERRORS.has(error.problem?.code ?? "")
    ? failureMessage(error.problem?.detail ?? "", error)
    : null;
}

/** 외부 서비스 API 키의 상태와 저장, 교체, 지우기. 값은 서버가 돌려주지 않는다. */
export function ProviderCredentialSection({ canEdit, requireCurrentAdmin, sessionKey, settings }: {
  canEdit: boolean;
  requireCurrentAdmin: () => void;
  sessionKey: string;
  settings: ReturnType<typeof useAdminSettings>;
}) {
  const current = settings.data?.data;
  if (!current) {
    return (
      <SettingsSection title={TITLE}>
        <SettingsBoundary
          errorMessage={failureMessage("외부 서비스 키 상태를 불러오지 못했습니다.", settings.error)}
          loadingMessage="외부 서비스 키 상태를 불러오는 중입니다."
          onRetry={() => void settings.refetch()}
          sessionKey={sessionKey}
          state={settings.isError ? "error" : "loading"}
        />
      </SettingsSection>
    );
  }

  async function update(provider_keys: AdminSettingsUpdate["provider_keys"]) {
    requireCurrentAdmin();
    await updateAdminSettings({ provider_keys });
    requireCurrentAdmin();
    await settings.refetch();
  }

  return (
    <SecretSettingsForm
      canEdit={canEdit && current.writable}
      description="입력한 키만 바꿉니다. 저장한 값은 환경 변수보다 먼저 쓰고 30초 안에 반영됩니다."
      errorMessage={errorMessage}
      fields={current.provider_keys.map(providerKeyField)}
      onClear={canEdit ? (key) => update({ [key]: null }) : undefined}
      onSave={update}
      readOnlyNotice={canEdit && !current.writable ? WRITES_CLOSED : undefined}
      title={TITLE}
    />
  );
}
