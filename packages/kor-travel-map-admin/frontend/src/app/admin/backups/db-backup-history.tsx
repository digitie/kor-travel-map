"use client";
// SPDX-License-Identifier: GPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 Youn-sok Choi (digitie)
//
// Manager가 공용 엔진(`kortravelcommon.db_backup` manifest v1)으로 만든 Map DB 백업 이력.
// 읽기 전용이다 — 복원 교체·되돌림·삭제는 Manager(ktdctl)가 실행한다(common
// docs/architecture/backup-restore.md §2·§9). 이 화면은 이력 표와 quick 검증만 보인다.

import { BackupHistoryTable } from "@kor-travel/ui/backup-restore";
import { formatBytes } from "@kor-travel/ui/backup-restore-model";
import { ShieldCheckIcon } from "lucide-react";
import { useMemo, useState } from "react";

import {
  type DbBackupDetailResponse,
  type DbBackupRef,
  useDbBackupDetail,
  useDbBackupHistory,
} from "@/api/backups";
import { DetailList, type DetailItem } from "@/components/detail-list";
import { JsonViewer } from "@/components/json-viewer";
import { SectionCard } from "@/components/section-card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";

const RESTORE_OWNER_NOTE =
  "복원 교체는 Manager(ktdctl)가 공용 엔진으로 실행합니다. Map은 이력과 검증만 봅니다.";

type DbBackupDetail = DbBackupDetailResponse["data"];

function VerifyResult({ verify }: { verify: NonNullable<DbBackupDetail["verify"]> }) {
  return (
    <Alert variant={verify.ok ? "default" : "destructive"}>
      <AlertTitle>{verify.ok ? "quick 검증 통과" : "quick 검증 실패"}</AlertTitle>
      <AlertDescription>
        {verify.findings.length === 0 ? (
          <p>manifest·SHA256SUMS·덤프 sha256이 모두 일치합니다.</p>
        ) : (
          <ul className="flex flex-col gap-1" data-testid="db-backup-verify-findings">
            {verify.findings.map((finding) => (
              // 엔진 finding은 (code, message) 쌍이 artifact 안에서 겹치지 않는다(파일별 메시지).
              <li key={`${finding.code}:${finding.message}`}>
                <code className="text-xs">{finding.code}</code>
                {finding.blocking ? " (차단)" : ""}
                {finding.message ? ` — ${finding.message}` : ""}
              </li>
            ))}
          </ul>
        )}
      </AlertDescription>
    </Alert>
  );
}

function DbBackupDetailCard({ selected }: { selected: DbBackupRef }) {
  const [verifyRequested, setVerifyRequested] = useState(false);
  const plain = useDbBackupDetail(selected, false);
  const verified = useDbBackupDetail(verifyRequested ? selected : null, true);
  const detail = (verifyRequested ? verified.data : undefined)?.data ?? plain.data?.data;
  const error = plain.error ?? verified.error;

  const items: DetailItem[] = detail
    ? [
        { label: "역할", value: detail.record.role, mono: true },
        {
          label: "생성",
          value: formatDateTime(detail.record.created_at ?? null),
          numeric: true,
        },
        { label: "DB", value: detail.record.database ?? null, mono: true },
        { label: "덤프 크기", value: formatBytes(detail.record.size_bytes), numeric: true },
        { label: "schema revision", value: detail.record.schema_revision ?? null, mono: true },
        { label: "PostgreSQL", value: detail.record.server_version ?? null },
        { label: "원본 instance", value: detail.record.source_instance ?? null },
        { label: "보존", value: detail.record.retention ?? null },
        { label: "sha256", value: detail.record.sha256 ?? null, mono: true, copyable: true },
      ]
    : [];

  return (
    <SectionCard
      actions={
        <Button
          loading={verified.isFetching}
          size="sm"
          type="button"
          variant="outline"
          onClick={() => {
            if (verifyRequested) {
              void verified.refetch();
            } else {
              setVerifyRequested(true);
            }
          }}
        >
          <ShieldCheckIcon data-icon="inline-start" />
          quick 검증
        </Button>
      }
      description={<span className="font-mono">{selected.backupId}</span>}
      headingLevel={3}
      title="DB 백업 상세"
    >
      {error ? (
        <Alert variant="destructive">
          <AlertTitle>상세 조회 실패</AlertTitle>
          <AlertDescription>{error.message}</AlertDescription>
        </Alert>
      ) : null}
      {detail ? (
        <div className="flex flex-col gap-3">
          {detail.record.state === "unreadable" ? (
            <Alert variant="destructive">
              <AlertTitle>manifest를 읽을 수 없습니다</AlertTitle>
              <AlertDescription>
                <code className="text-xs">{detail.record.reason ?? "MANIFEST_INVALID"}</code>
              </AlertDescription>
            </Alert>
          ) : null}
          <DetailList items={items} layout="inline" />
          {detail.verify ? <VerifyResult verify={detail.verify} /> : null}
          <div className="flex flex-col gap-1">
            <span className="text-2xs font-medium text-text-secondary">파일</span>
            <ul className="flex flex-col gap-1 text-xs" aria-label="DB 백업 파일">
              {detail.files.map((file) => (
                <li className="flex items-center gap-2" key={file.name}>
                  <span className="font-mono">{file.name}</span>
                  <span className="tabular-nums text-text-secondary">
                    {formatBytes(file.size_bytes)}
                  </span>
                  {file.engine ? null : <Badge variant="neutral">부가 파일</Badge>}
                </li>
              ))}
            </ul>
          </div>
          {detail.manifest ? (
            <div className="flex flex-col gap-1">
              <span className="text-2xs font-medium text-text-secondary">manifest</span>
              <JsonViewer aria-label="DB backup manifest" maxHeight="sm" value={detail.manifest} />
            </div>
          ) : null}
        </div>
      ) : plain.isLoading ? (
        <p className="text-xs text-text-tertiary">불러오는 중…</p>
      ) : null}
    </SectionCard>
  );
}

/** Manager DB 백업 이력(공용 이력 표) + 선택 행 상세. */
export function DbBackupHistory() {
  const history = useDbBackupHistory();
  const [selected, setSelected] = useState<DbBackupRef | null>(null);
  const data = history.data?.data;
  const expectedIntervalHours = useMemo(() => {
    const hours = data?.expected_interval_hours;
    if (!data || hours == null) {
      return undefined;
    }
    return Object.fromEntries(data.roles.map((role) => [role, hours]));
  }, [data]);

  return (
    <SectionCard
      description={RESTORE_OWNER_NOTE}
      headingLevel={2}
      title="DB 백업 이력 (Manager)"
    >
      {data && !data.configured ? (
        <p className="text-xs text-text-tertiary" data-testid="db-backup-history-unconfigured">
          DB 백업 root가 설정되지 않았습니다. Manager 백업 root를
          KOR_TRAVEL_MAP_API_DB_BACKUP_ROOT에 읽기 전용으로 mount하면 이력이 보입니다.
        </p>
      ) : (
        <div className="flex flex-col gap-6">
          <BackupHistoryTable
            emptyText="Manager DB 백업 artifact가 없습니다."
            error={history.error ? `이력: ${history.error.message}` : undefined}
            expectedIntervalHours={expectedIntervalHours}
            formatTime={(iso) => formatDateTime(iso)}
            isLoading={history.isLoading}
            items={data?.items ?? []}
            renderActions={(item) => (
              <Button
                aria-label={`${item.role} ${item.backup_id} 상세`}
                size="sm"
                type="button"
                variant="ghost"
                onClick={() => setSelected({ role: item.role, backupId: item.backup_id })}
              >
                상세
              </Button>
            )}
          />
          {selected ? (
            <DbBackupDetailCard
              key={`${selected.role}/${selected.backupId}`}
              selected={selected}
            />
          ) : null}
        </div>
      )}
    </SectionCard>
  );
}
