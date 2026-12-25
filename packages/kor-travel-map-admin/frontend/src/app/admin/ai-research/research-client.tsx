"use client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { RefreshCwIcon } from "lucide-react";
import { failureMessage } from "@/api/error-message";
import {
  changePlace,
  listPlaces,
  statusLabel,
  type Change,
  type Place,
} from "@/api/place-research";
import { useAdminLeaveGuard } from "@/components/admin-leave-guard";
import { ShellActionLabel } from "@/components/shell-action-label";
import { AdminShell } from "@/components/admin-shell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { NativeSelectOption } from "@/components/ui/native-select-option";
import { useConfirm } from "@/components/confirm-dialog";
import { Editor } from "./editor";

const message = {
  refresh: [
    "다시 조사할까요?",
    "새 조사에 비용이 발생하며 성공하면 직접 편집한 내용도 바뀝니다.",
    "다시 조사",
  ],
  delete: [
    "조사 결과를 삭제할까요?",
    "저장된 사진도 삭제합니다. 원본 장소와 여행 일정은 유지합니다.",
    "결과 삭제",
  ],
  remove: [
    "사진 한 장을 삭제할까요?",
    "저장한 사진은 되돌릴 수 없습니다.",
    "사진 삭제",
  ],
};

function Queue({
  rows,
  current,
  open,
}: {
  rows: Place[];
  current?: string;
  open: (id: string) => void;
}) {
  return (
    <ul className="divide-y">
      {rows.map((row) => (
        <li key={row.feature_id}>
          <button
            type="button"
            className="flex min-h-14 w-full items-center justify-between gap-4 p-3 text-left text-sm hover:bg-muted aria-pressed:bg-accent"
            aria-pressed={current === row.feature_id}
            onClick={() => open(row.feature_id)}
          >
            <span className="min-w-0 break-words font-medium">
              {row.name}
              <span className="mt-1 block text-xs font-normal text-muted-foreground">
                {row.category}
              </span>
            </span>
            <span className="shrink-0 text-xs">{statusLabel[row.status]}</span>
          </button>
        </li>
      ))}
    </ul>
  );
}

function useResearch() {
  const [query, setQuery] = useState({ q: "", status: "", offset: 0 });
  const [selected, setSelected] = useState("");
  // 목록이 갱신돼도 편집을 시작한 판으로 저장해 다른 사람의 수정을 덮어쓰지 않는다.
  const [editing, setEditing] = useState<Place | null>(null);
  const [draftKey, setDraftKey] = useState(0);
  const cache = useQueryClient();
  const confirm = useConfirm();
  const list = useQuery({
    queryKey: ["place-research", query],
    queryFn: ({ signal }) =>
      listPlaces(query.q, query.status, query.offset, signal),
    refetchOnWindowFocus: false,
  });
  const inFlight = useRef(false);
  const change = useMutation({
    mutationFn: changePlace,
    onSuccess: async (_, action) => {
      if (action.action === "delete") {
        setSelected("");
        if (list.data?.data.items.length === 1 && query.offset > 0)
          setQuery({ ...query, offset: query.offset - 20 });
      }
      await cache.invalidateQueries({ queryKey: ["place-research"] });
      if (action.action === "save") setEditing(null);
    },
  });
  async function submit(cmd: Change) {
    if (cmd.action !== "save") {
      const [title, description, confirmLabel] = message[cmd.action];
      if (
        !(await confirm({
          title,
          description,
          confirmLabel,
          destructive: cmd.action !== "refresh",
        }))
      )
        return;
    }
    // 다시 그리기 전에 Enter나 클릭이 한 번 더 와도 한 번만 보낸다.
    if (inFlight.current) return;
    inFlight.current = true;
    change.mutate(cmd, {
      onSettled: () => {
        inFlight.current = false;
      },
    });
  }
  async function discard() {
    if (change.isPending) return false;
    if (!editing) return true;
    if (
      !(await confirm({
        title: "수정한 내용을 버릴까요?",
        description: "저장하지 않은 내용은 사라집니다.",
        confirmLabel: "수정 내용 버리기",
        destructive: true,
      }))
    )
      return false;
    setEditing(null);
    setDraftKey((value) => value + 1);
    change.reset();
    return true;
  }
  useAdminLeaveGuard(editing !== null, change.isPending, discard);
  const page = list.data?.data;
  const current =
    editing ??
    page?.items.find((row) => row.feature_id === selected) ??
    page?.items[0];
  return {
    list,
    query,
    setQuery,
    change,
    editing,
    current,
    draftKey,
    setEditing,
    page,
    discard,
    submit,
    setSelected,
  };
}

function ChangeNotice({
  editing,
  pending,
  status,
  error,
  onDiscard,
}: {
  editing: boolean;
  pending: boolean;
  status: "idle" | "pending" | "error" | "success";
  error: unknown;
  onDiscard: () => void;
}) {
  return (
    <>
      {status === "error" && (
        <p role="alert" className="mb-3 text-sm text-destructive">
          {failureMessage(
            "처리하지 못했습니다. 입력 형식과 권한을 확인하고 최신 내용을 다시 불러오세요.",
            error,
          )}
        </p>
      )}
      {status === "success" && (
        <p role="status" className="mb-3 text-sm">
          변경 사항을 반영했습니다.
        </p>
      )}
      {editing && (
        <div className="mb-3 flex flex-wrap items-center gap-2 text-sm">
          <p role="status">
            저장하거나 수정을 취소한 뒤 다시 조사하거나 삭제할 수 있습니다.
          </p>
          <Button
            type="button"
            variant="outline"
            disabled={pending}
            onClick={onDiscard}
          >
            수정 취소
          </Button>
        </div>
      )}
    </>
  );
}

export function ResearchClient() {
  const {
    list,
    query,
    setQuery,
    change,
    editing,
    current,
    draftKey,
    setEditing,
    page,
    discard,
    submit,
    setSelected,
  } = useResearch();
  async function search(fields: FormData) {
    if (!(await discard())) return;
    setQuery({
      q: String(fields.get("q") ?? ""),
      status: String(fields.get("status") ?? ""),
      offset: 0,
    });
    setSelected("");
    change.reset();
  }
  return (
    <AdminShell
      title="AI 장소 조사"
      description="Pinvi 여행에서 요청한 장소의 조사 결과와 사진을 관리합니다."
      actions={
        <Button
          type="button"
          variant="outline"
          loading={list.isFetching}
          disabled={change.isPending}
          onClick={async () => {
            if (await discard()) void list.refetch();
          }}
        >
          <RefreshCwIcon data-icon="inline-start" />
          <ShellActionLabel>새로고침</ShellActionLabel>
        </Button>
      }
    >
      <form
        className="mb-4 flex flex-wrap gap-2"
        action={(fields) => {
          void search(fields);
        }}
      >
        <Input
          key={"name-" + query.q}
          defaultValue={query.q}
          name="q"
          className="max-w-sm"
          aria-label="장소 검색"
          placeholder="장소명 또는 장소 ID"
          maxLength={200}
        />
        <NativeSelect
          key={"status-" + query.status}
          defaultValue={query.status}
          name="status"
          aria-label="조사 상태"
        >
          <NativeSelectOption value="">전체 상태</NativeSelectOption>
          {Object.entries(statusLabel).map(([value, label]) => (
            <NativeSelectOption key={value} value={value}>
              {label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <Button type="submit" disabled={change.isPending}>
          검색
        </Button>
      </form>
      {list.isPending && <p role="status">조사 목록을 불러오는 중입니다.</p>}
      {list.isError && (
        <p role="alert">
          {failureMessage("조사 목록을 읽을 수 없습니다. 새로고침해 주세요.", list.error)}
        </p>
      )}
      <ChangeNotice
        editing={editing !== null}
        pending={change.isPending}
        status={change.status}
        error={change.error}
        onDiscard={() => void discard()}
      />
      {page && page.total === 0 && !editing && (
        <p className="py-6 text-sm text-muted-foreground">
          조건에 맞는 조사 요청이 없습니다.
        </p>
      )}
      {page && (page.total > 0 || editing) && (
        <div className="grid items-start gap-6 lg:grid-cols-[minmax(16rem,1fr)_minmax(0,2fr)]">
          <div className="overflow-hidden rounded-lg border">
            <div className="flex items-center justify-between gap-3 border-b px-3 py-2">
              <span className="text-sm">
                총 {page.total.toLocaleString()}곳
              </span>
              <div className="flex gap-1">
                <Button
                  size="sm"
                  type="button"
                  variant="outline"
                  disabled={change.isPending || query.offset === 0}
                  onClick={async () => {
                    if (await discard())
                      setQuery({ ...query, offset: query.offset - 20 });
                  }}
                >
                  이전
                </Button>
                <Button
                  size="sm"
                  type="button"
                  variant="outline"
                  disabled={change.isPending || query.offset + 20 >= page.total}
                  onClick={async () => {
                    if (await discard())
                      setQuery({ ...query, offset: query.offset + 20 });
                  }}
                >
                  다음
                </Button>
              </div>
            </div>
            <div className="max-h-64 overflow-y-auto lg:max-h-[70vh]">
              <Queue
                rows={page.items}
                current={current?.feature_id}
                open={async (id) => {
                  if (id === current?.feature_id || !(await discard())) return;
                  setSelected(id);
                  change.reset();
                }}
              />
            </div>
          </div>
          {current && (
            <Editor
              key={`${current.feature_id}-${current.revision}-${draftKey}`}
              editing={editing !== null}
              onEdit={() => {
                if (!editing) {
                  change.reset();
                  setEditing(current);
                }
              }}
              place={current}
              pending={change.isPending ? change.variables : null}
              submit={(cmd) => void submit(cmd)}
            />
          )}
        </div>
      )}
    </AdminShell>
  );
}
