"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { SecretSettingsForm, SettingsBoundary, SettingsSection } from "@kor-travel/ui/settings";
import { useState } from "react";

import {
  updateAdminSettings,
  type AdminSettingsUpdate,
  type ProviderCredentialRecord,
  type useAdminSettings,
} from "@/api/adminSettings";
import { useConfirm } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";

const TITLE = "외부 서비스 API 키";
const WRITES_CLOSED =
  "암호화 key(KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY)가 없어 키를 저장할 수 없습니다. 저장한 값이 없는 키는 환경 변수 값을 씁니다.";
const KST = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul",
  dateStyle: "short",
  timeStyle: "short",
});

function sourceText(item: ProviderCredentialRecord) {
  if (item.source === "db") {
    const at = item.updated_at ? new Date(item.updated_at) : null;
    return [
      "관리 화면에서 저장한 값",
      at && !Number.isNaN(at.getTime()) ? KST.format(at) : null,
      item.updated_by,
    ].filter(Boolean).join(" · ");
  }
  if (item.source === "env") return `환경 변수 ${item.env_var}`;
  // 수집 서버의 환경 변수는 API 서버에서 보이지 않는다.
  return item.consumer === "dagster"
    ? `저장한 값 없음 · 수집 서버의 환경 변수 ${item.env_var}를 씁니다`
    : `저장한 값 없음 · 환경 변수 ${item.env_var}도 없습니다`;
}

/** 외부 서비스 API 키의 상태와 저장·교체·삭제. 값은 서버가 돌려주지 않는다. */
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
          errorMessage="외부 서비스 키 상태를 불러오지 못했습니다."
          loadingMessage="외부 서비스 키 상태를 불러오는 중입니다."
          onRetry={() => void settings.refetch()}
          sessionKey={sessionKey}
          state={settings.isError ? "error" : "loading"}
        />
      </SettingsSection>
    );
  }
  const editable = canEdit && current.writable;

  async function update(body: AdminSettingsUpdate) {
    requireCurrentAdmin();
    await updateAdminSettings(body);
    requireCurrentAdmin();
    await settings.refetch();
  }

  return (
    <>
      <SecretSettingsForm
        canEdit={editable}
        description="입력한 키만 바꿉니다. 저장한 값은 환경 변수보다 먼저 쓰고 30초 안에 반영됩니다."
        fields={current.provider_credentials.map((item) => ({
          key: item.name,
          // 읽기 전용 목록은 설명을 그리지 않으므로 출처를 이름 아래에 붙인다.
          label: editable ? item.label : (
            <>
              {item.label}
              <span className="block text-xs font-normal text-muted-foreground">{sourceText(item)}</span>
            </>
          ),
          description: sourceText(item),
          status: item.status,
        }))}
        onSave={(changed) => update({ provider_credentials: changed })}
        readOnlyNotice={canEdit && !current.writable ? WRITES_CLOSED : undefined}
        title={TITLE}
      />
      {canEdit ? (
        <StoredCredentials
          items={current.provider_credentials.filter((item) => item.source === "db")}
          onClear={(name) => update({ clear_provider_credentials: [name] })}
        />
      ) : null}
    </>
  );
}

function StoredCredentials({ items, onClear }: {
  items: ProviderCredentialRecord[];
  onClear: (name: string) => Promise<void>;
}) {
  const confirm = useConfirm();
  const [pending, setPending] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "status" | "alert"; text: string } | null>(null);
  if (items.length === 0 && !notice) return null;

  async function clear(item: ProviderCredentialRecord) {
    const accepted = await confirm({
      title: `${item.label}의 저장한 값을 삭제할까요?`,
      description: `삭제하면 환경 변수 ${item.env_var}의 값을 씁니다. 환경 변수도 없으면 이 키를 쓰는 작업이 실패합니다.`,
      confirmLabel: "삭제",
      destructive: true,
    });
    if (!accepted) return;
    setPending(item.name);
    setNotice(null);
    try {
      await onClear(item.name);
      setNotice({ tone: "status", text: `${item.label}의 저장한 값을 삭제했습니다.` });
    } catch {
      setNotice({ tone: "alert", text: "저장한 값을 삭제하지 못했습니다. 다시 시도하세요." });
    } finally {
      setPending(null);
    }
  }

  return (
    <SettingsSection
      description="삭제하면 환경 변수의 값으로 돌아갑니다."
      title="저장한 키 삭제"
    >
      {items.length > 0 ? (
        <ul className="m-0 grid list-none gap-2 p-0">
          {items.map((item) => (
            <li className="flex flex-wrap items-center justify-between gap-2" key={item.name}>
              <span className="min-w-0 text-sm">{item.label}</span>
              <Button
                aria-label={`${item.label} 저장한 값 삭제`}
                disabled={pending !== null}
                loading={pending === item.name}
                onClick={() => void clear(item)}
                size="sm"
                type="button"
                variant="outline"
              >
                삭제
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
      {notice ? <p className="m-0 mt-2 text-sm" role={notice.tone}>{notice.text}</p> : null}
    </SettingsSection>
  );
}
