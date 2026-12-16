"use client";

import { OpeningHoursList } from "@kor-travel/ui/opening-hours";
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

type Props = { place: Place; busy: boolean; submit: (change: Change) => void };
function Photos({ place, busy, submit }: Props) {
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
          <Button
            disabled={busy}
            variant="outline"
            size="sm"
            type="button"
            onClick={() =>
              submit({ action: "remove", place, id: photo.photo_id })
            }
          >
            사진 삭제
          </Button>
        </figure>
      ))}
    </div>
  );
}

export function Editor({
  place,
  busy,
  submit,
  editing,
  onEdit,
}: Props & { editing: boolean; onEdit: () => void }) {
  const [draft, setDraft] = useState<Result>(() =>
    structuredClone(place.result),
  );
  const [hours, setHours] = useState(() =>
    draft.opening_hours ? JSON.stringify(draft.opening_hours, null, 2) : "",
  );
  const [invalid, setInvalid] = useState(false);
  const put = (value: Partial<Result>) => {
    onEdit();
    setDraft({ ...draft, ...value });
  };
  const waiting = place.status === "queued" || place.status === "running";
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
          disabled={busy || waiting || editing}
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
      <Photos place={place} busy={busy || waiting || editing} submit={submit} />
      <form
        action={() => {
          try {
            const opening_hours = hours.trim() ? JSON.parse(hours) : null;
            if (
              opening_hours !== null &&
              (Array.isArray(opening_hours) ||
                typeof opening_hours !== "object")
            )
              throw Error();
            setInvalid(false);
            submit({
              action: "save",
              place,
              result: { ...draft, opening_hours },
            });
          } catch {
            setInvalid(true);
          }
        }}
      >
        <fieldset disabled={busy || waiting} className="space-y-4 text-sm">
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
          <HoursSummary data={draft.opening_hours} />
          <details open={invalid || undefined}>
            <summary className="cursor-pointer font-medium">
              상세 운영시간 편집
            </summary>
            <p className="my-2 text-xs text-muted-foreground">
              일요일은 0, 토요일은 6입니다. 자정을 넘기면 종료 요일을 다음 날로
              입력하세요.
            </p>
            <label className="block space-y-1">
              상세 운영시간 · JSON
              <Textarea
                rows={7}
                className="font-mono text-xs"
                value={hours}
                onChange={(e) => {
                  onEdit();
                  setHours(e.target.value);
                }}
              />
            </label>
          </details>
          {invalid && (
            <p role="alert">운영시간은 JSON 객체로 입력하거나 비워 주세요.</p>
          )}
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
          <div className="flex justify-between gap-3">
            <Button
              type="button"
              variant="destructive"
              disabled={editing}
              onClick={() => submit({ action: "delete", place })}
            >
              조사 결과 삭제
            </Button>
            <Button type="submit">수정 저장</Button>
          </div>
        </fieldset>
      </form>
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

function HoursSummary({ data }: { data: Result["opening_hours"] }) {
  const weekdays = ["일", "월", "화", "수", "목", "금", "토"];
  const clock = (time: string) => time.slice(0, 2) + ":" + time.slice(2);
  const week = data?.periods?.map(({ open, close }) => ({
    label: weekdays[open.day] + "요일",
    value: close
      ? clock(open.time) +
        " ~ " +
        (open.day === close.day ? "" : "다음 날 ") +
        clock(close.time)
      : "연중무휴 24시간",
  }));
  return week?.length ? (
    <OpeningHoursList week={week} />
  ) : (
    <p className="text-muted-foreground">확인된 주간 운영시간이 없습니다.</p>
  );
}
