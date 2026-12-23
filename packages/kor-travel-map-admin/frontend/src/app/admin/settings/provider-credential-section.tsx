"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app

import { Badge } from "@kor-travel/ui/badge";
import { SecretSettingsForm, SettingsBoundary, SettingsSection } from "@kor-travel/ui/settings";
import { useEffect, useRef, useState } from "react";

import {
  updateAdminSettings,
  type AdminSettingsUpdate,
  type ProviderCredentialRecord,
  type useAdminSettings,
} from "@/api/adminSettings";
import { ApiClientError } from "@/api/client";
import { useConfirm } from "@/components/confirm-dialog";
import { Button } from "@/components/ui/button";

const TITLE = "외부 서비스 API 키";
const WRITES_CLOSED =
  "암호화 키(KOR_TRAVEL_MAP_CREDENTIAL_ENCRYPTION_KEY)가 없어 키를 저장할 수 없습니다. 저장한 값이 없는 키는 환경 변수 값을 씁니다.";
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
    ? `수집 서버의 환경 변수 ${item.env_var}를 씁니다`
    : `저장한 값과 환경 변수 ${item.env_var}가 모두 없습니다`;
}

/**
 * 수집 서버만 읽는 키는 환경 변수가 있는지 API가 알 수 없다. 공용 표시 "미설정"은 키가 없다는 뜻으로
 * 읽히므로 숨기고 저장 여부만 보인다. 공용 부품이 표시 글자를 받으면 없앤다.
 */
const HIDE_COMMON_BADGE =
  "[&_[data-slot=secret-field]:has([data-slot=credential-not-stored])_[data-slot=secret-status-badge]]:hidden";

function CredentialLabel({ item, showSource }: { item: ProviderCredentialRecord; showSource: boolean }) {
  return (
    <>
      {item.label}
      {item.source === "none" && item.consumer === "dagster" ? (
        <Badge className="ml-2" data-slot="credential-not-stored" tone="neutral">저장 안 함</Badge>
      ) : null}
      {/* 읽기 전용 목록은 설명을 그리지 않으므로 출처를 이름 아래에 붙인다. */}
      {showSource ? (
        <span className="block text-xs font-normal text-muted-foreground">{sourceText(item)}</span>
      ) : null}
    </>
  );
}

/** 서버가 값을 거절한 이유. 공용 폼의 안내는 문구가 고정돼 있어 따로 보인다. 입력한 값은 들어 있지 않다. */
function rejectionReason(error: unknown) {
  return error instanceof ApiClientError && error.problem?.code === "INVALID_PROVIDER_CREDENTIAL"
    ? error.problem.detail
    : null;
}

/** 외부 서비스 API 키의 상태와 저장·교체·삭제. 값은 서버가 돌려주지 않는다. */
export function ProviderCredentialSection({ canEdit, requireCurrentAdmin, sessionKey, settings }: {
  canEdit: boolean;
  requireCurrentAdmin: () => void;
  sessionKey: string;
  settings: ReturnType<typeof useAdminSettings>;
}) {
  const [rejection, setRejection] = useState<string | null>(null);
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

  async function save(changed: Record<string, string>) {
    setRejection(null);
    try {
      await update({ provider_credentials: changed });
    } catch (error) {
      setRejection(rejectionReason(error));
      throw error;
    }
  }

  return (
    <>
      {/* 입력을 고치면 공용 안내와 함께 앞의 거절 이유도 지운다. */}
      <div className={HIDE_COMMON_BADGE} onInput={() => setRejection(null)}>
        <SecretSettingsForm
          canEdit={editable}
          description="입력한 키만 바꿉니다. 공백 없이 8~1024자로 넣습니다. 저장한 값은 환경 변수보다 먼저 쓰고 30초 안에 반영됩니다."
          fields={current.provider_credentials.map((item) => ({
            key: item.name,
            label: <CredentialLabel item={item} showSource={!editable} />,
            description: sourceText(item),
            status: item.status,
          }))}
          onSave={save}
          readOnlyNotice={canEdit && !current.writable ? WRITES_CLOSED : undefined}
          title={TITLE}
        />
        {rejection ? <p className="m-0 mt-2 text-sm text-destructive" role="alert">{rejection}</p> : null}
      </div>
      {canEdit ? (
        <StoredCredentials
          items={current.provider_credentials.filter((item) => item.source === "db")}
          onClear={async (name) => {
            setRejection(null);
            await update({ clear_provider_credentials: [name] });
          }}
        />
      ) : null}
    </>
  );
}

function StoredCredentials({ items, onClear }: {
  items: ProviderCredentialRecord[];
  onClear: (name: string) => Promise<void>;
}) {
  const askConfirm = useConfirm();
  const [pending, setPending] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "status" | "alert"; text: string } | null>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const succeeded = notice?.tone === "status";
  // 삭제한 행의 버튼이 사라지므로 초점을 결과 안내로 옮긴다. 확인 창이 초점을 되돌린 뒤 대상이 사라진
  // 경우도 한 번 더 바로잡는다(공용 공개 API 키 폐기와 같은 방식).
  useEffect(() => {
    if (!succeeded) return undefined;
    noticeRef.current?.focus();
    const timer = setTimeout(() => {
      if (!document.activeElement || document.activeElement === document.body) noticeRef.current?.focus();
    }, 300);
    return () => clearTimeout(timer);
  }, [succeeded]);
  if (items.length === 0 && !notice) return null;

  async function clear(item: ProviderCredentialRecord) {
    const accepted = await askConfirm({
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
      <p className="m-0 text-sm not-empty:mt-2" ref={noticeRef} role="status" tabIndex={-1}>
        {succeeded ? notice.text : null}
      </p>
      {notice?.tone === "alert" ? <p className="m-0 mt-2 text-sm" role="alert">{notice.text}</p> : null}
    </SettingsSection>
  );
}
