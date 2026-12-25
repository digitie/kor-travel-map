"use client";

import { OpeningHoursEditor } from "@kor-travel/ui/opening-hours-editor";
import Image from "next/image";
import { formatDateTime } from "@/lib/format";
import { useState } from "react";
import { Trash2Icon } from "lucide-react";
import { BASE_URL } from "@/api/client";
import {
  ROOT,
  type Change,
  type Place,
  type Result,
} from "@/api/place-research";
import { AdminOnly } from "@/components/admin-only";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { NativeSelectOption } from "@/components/ui/native-select-option";
import { Textarea } from "@/components/ui/textarea";

const costs = [
  ["signature_menus", "대표 메뉴"],
  ["recommended_menus", "추천 메뉴"],
  ["prices", "이용 요금"],
] as const;
type Cost = { name: string; price?: string | null };
const lines = (raw: string) =>
  raw
    .split("\n")
    .map((v) => v.trim())
    .filter(Boolean);
function PriceList({
  label,
  items,
  onChange,
}: {
  label: string;
  items: Cost[];
  onChange: (value: Cost[]) => void;
}) {
  const [keys, setKeys] = useState(() => items.map(() => crypto.randomUUID()));
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-semibold">{label}</legend>
      {items.map((item, i) => (
        <div key={keys[i]} className="flex items-center gap-2">
          <Input
            aria-label={label + " " + (i + 1) + " 이름"}
            value={item.name}
            required
            maxLength={300}
            placeholder="이름"
            onChange={(e) =>
              onChange(items.with(i, { ...item, name: e.target.value }))
            }
          />
          <Input
            aria-label={label + " " + (i + 1) + " 가격"}
            value={item.price ?? ""}
            maxLength={300}
            placeholder="가격 미확인"
            onChange={(e) =>
              onChange(
                items.with(i, { ...item, price: e.target.value || null }),
              )
            }
          />
          <Button
            type="button"
            variant="ghost"
            aria-label={label + " " + (i + 1) + " 삭제"}
            onClick={() => {
              setKeys(keys.filter((_, n) => n !== i));
              onChange(items.filter((_, n) => n !== i));
            }}
          >
            <Trash2Icon />
          </Button>
        </div>
      ))}
      <Button
        variant="outline"
        size="sm"
        type="button"
        disabled={items.length >= 100}
        onClick={() => {
          setKeys([...keys, crypto.randomUUID()]);
          onChange([...items, { name: "" }]);
        }}
      >
        {label} 추가
      </Button>
    </fieldset>
  );
}

type Submit = (change: Change) => void;
function Photos({
  place,
  blocked,
  removingId,
  submit,
}: {
  place: Place;
  blocked: boolean;
  removingId: string | null;
  submit: Submit;
}) {
  if (!place.photos.length)
    return (
      <p className="text-sm text-muted-foreground">
        저장된 대표 사진이 없습니다.
      </p>
    );
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {place.photos.map((photo, i) => (
        <figure key={photo.photo_id} className="min-w-0 space-y-1">
          <Image
            unoptimized
            width={600}
            height={400}
            src={
              BASE_URL +
              ROOT +
              "/" +
              place.feature_id +
              "/photos/" +
              photo.photo_id
            }
            alt={place.name + " 대표 사진 " + (i + 1)}
            className="h-auto max-h-64 w-full object-contain"
            loading="lazy"
          />
          <figcaption className="break-words text-xs text-muted-foreground">
            {photo.caption}{" "}
            <a
              className="underline"
              href={photo.source_url}
              target="_blank"
              rel="noreferrer"
            >
              원본 출처
            </a>
          </figcaption>
          <AdminOnly>
            <Button
              disabled={blocked}
              loading={removingId === photo.photo_id}
              variant="outline"
              size="sm"
              type="button"
              onClick={() =>
                submit({ action: "remove", place, id: photo.photo_id })
              }
            >
              사진 삭제
            </Button>
          </AdminOnly>
        </figure>
      ))}
    </div>
  );
}

export function Editor({
  place,
  pending,
  submit,
  editing,
  onEdit,
}: {
  place: Place;
  /** 처리 중인 요청. 그 요청을 보낸 단추만 진행 표시를 하고 나머지는 막는다. */
  pending: Change | null | undefined;
  submit: Submit;
  editing: boolean;
  onEdit: () => void;
}) {
  const [draft, setDraft] = useState<Result>(() =>
    structuredClone(place.result),
  );
  const [hoursError, setHoursError] = useState<string | null>(null);
  const put = (value: Partial<Result>) => {
    onEdit();
    setDraft({ ...draft, ...value });
  };
  const locked =
    pending != null || place.status === "queued" || place.status === "running";
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-lg font-semibold">{place.name}</h2>
          <p className="text-xs text-muted-foreground">
            {place.category} · {formatDateTime(place.updated_at)}
          </p>
        </div>
        <Button
          type="button"
          variant="outline"
          disabled={locked || editing}
          loading={pending?.action === "refresh"}
          onClick={() => submit({ place, action: "refresh" })}
        >
          다시 조사
        </Button>
      </div>
      {place.error_code && (
        <p role="alert" className="text-sm text-destructive">
          조사를 완료하지 못했습니다. 이전 결과가 있으면 그대로 표시합니다.
        </p>
      )}
      <Photos
        place={place}
        blocked={locked || editing}
        removingId={pending?.action === "remove" ? pending.id : null}
        submit={submit}
      />
      <form
        className="space-y-4 text-sm"
        action={() => {
          if (!hoursError && !locked)
            submit({ action: "save", place, result: draft });
        }}
      >
        <fieldset disabled={locked} className="space-y-4 text-sm">
          <label className="block space-y-1">
            영업 상태
            <NativeSelect
              value={draft.closed == null ? "unknown" : String(draft.closed)}
              onChange={(e) =>
                put({
                  closed:
                    e.target.value === "unknown"
                      ? null
                      : e.target.value === "true",
                })
              }
            >
              <NativeSelectOption value="unknown">확인 필요</NativeSelectOption>
              <NativeSelectOption value="false">영업 중</NativeSelectOption>
              <NativeSelectOption value="true">폐업</NativeSelectOption>
            </NativeSelect>
          </label>
          <label className="block space-y-1">
            장소 설명
            <Textarea
              rows={7}
              value={draft.description ?? ""}
              onChange={(e) => put({ description: e.target.value || null })}
            />
          </label>
          <label className="block space-y-1">
            리뷰 요약
            <Textarea
              rows={4}
              value={draft.review_summary ?? ""}
              onChange={(e) => put({ review_summary: e.target.value || null })}
            />
          </label>
          <OpeningHoursEditor
            defaultValue={place.result.opening_hours ?? null}
            onErrorChange={(message) => {
              onEdit();
              setHoursError(message);
            }}
            onChange={(next) =>
              put({
                opening_hours: next
                  ? {
                      ...next,
                      partial: next.partial ?? false,
                      timezone: next.timezone ?? "Asia/Seoul",
                      special_days: place.result.opening_hours?.special_days,
                    }
                  : null,
              })
            }
          />
          {costs.map(([key, label]) => (
            <PriceList
              key={key}
              label={label}
              items={draft[key] ?? []}
              onChange={(items) => put({ [key]: items })}
            />
          ))}
          <label className="block space-y-1">
            홈페이지
            <Input
              type="url"
              placeholder="https://"
              value={draft.homepage_url ?? ""}
              onChange={(e) => put({ homepage_url: e.target.value || null })}
            />
          </label>
          <Links
            title="숙박 예약 링크"
            urls={draft.booking_urls}
            onChange={(value) => put({ booking_urls: value })}
          />
          <Links
            title="조사 출처"
            urls={draft.sources}
            onChange={(value) => put({ sources: value })}
          />
        </fieldset>
        {/* fieldset 밖에 둔다 — 안에 있으면 저장하는 동안 누른 단추까지 막혀 초점을 잃는다. */}
        <EditorActions
          canDelete={!locked && !editing}
          canSave={!locked && !hoursError}
          pending={pending?.action}
          onDelete={() => submit({ action: "delete", place })}
        />
      </form>
    </div>
  );
}

function EditorActions({
  canDelete,
  canSave,
  pending,
  onDelete,
}: {
  canDelete: boolean;
  canSave: boolean;
  pending: Change["action"] | undefined;
  onDelete: () => void;
}) {
  return (
    <div className="flex justify-between gap-3">
      <AdminOnly>
        <Button
          type="button"
          variant="destructive"
          disabled={!canDelete}
          loading={pending === "delete"}
          onClick={onDelete}
        >
          조사 결과 삭제
        </Button>
      </AdminOnly>
      <Button
        className="ml-auto"
        type="submit"
        disabled={!canSave}
        loading={pending === "save"}
      >
        수정 저장
      </Button>
    </div>
  );
}

function Links({
  title,
  urls,
  onChange,
}: {
  title: string;
  urls?: string[] | null;
  onChange: (value: string[]) => void;
}) {
  const [text, setText] = useState(() => urls?.join("\n") ?? "");
  return (
    <label className="block space-y-1">
      {title} · 한 줄에 한 주소
      <Textarea
        rows={3}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(lines(e.target.value));
        }}
      />
    </label>
  );
}
