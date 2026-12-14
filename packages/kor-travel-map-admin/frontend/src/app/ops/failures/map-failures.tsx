"use client";

import {
  FailureInbox, FailureSignatureDetail, OPS_DEFAULT_PAGE_SIZE, OpsListError, useOpsQuery,
  type FailureInboxFilters, type OpsFailureList, type OpsFailureSignature,
} from "@kor-travel/ui/ops";
import { useState } from "react";

import { mapOps } from "@/api/map-ops";
import { mapAllowedActions, type MapAccess } from "@/api/map-ops-actions";
import { useMapAccess, useMapControls } from "@/components/map-ops-controls";
import { MAP_FAILURES_HREF, mapFailureHref, mapRunHref } from "@/lib/admin-nav";

function visibleFailure(access: MapAccess, item: OpsFailureSignature) {
  return { ...item, allowed_actions: mapAllowedActions(access, "failure", item.allowed_actions) };
}

function Inbox({ access }: { access: MapAccess }) {
  const [filters, setFilters] = useState<FailureInboxFilters>({});
  const [cursor, setCursor] = useState<string | null>(null);
  const [pageSize, setPageSize] = useState(OPS_DEFAULT_PAGE_SIZE);
  const list = useOpsQuery(["failures", filters.state ?? null, !!filters.include_canceled, cursor, pageSize], async signal => {
    const { data, meta } = await mapOps.read<OpsFailureList>(signal, "/failures", {
      ...filters, cursor, page_size: pageSize,
    });
    const next = meta.page?.next_cursor;
    if (data.items.length > pageSize || new Set(data.items.map(item => item.signature)).size !== data.items.length ||
        (next != null && (!next.trim() || next === cursor))) throw new Error("실패 목록을 확인하세요.");
    return { items: data.items.map(item => visibleFailure(access, item)), meta };
  });
  const controls = useMapControls(access, list.refresh);
  return (
    <FailureInbox
      {...controls}
      items={list.data?.items ?? null} meta={list.data?.meta}
      filters={filters} onFiltersChange={next => { setCursor(null); setFilters(next); }}
      hasPrev={cursor !== null} onFirst={() => setCursor(null)} onNext={setCursor}
      pageSize={pageSize} onPageSize={size => { setCursor(null); setPageSize(size); }}
      links={{ signature: mapFailureHref, run: access.capabilities.has("dagster") ? mapRunHref : undefined }}
      loading={list.loading} error={list.failed ? "실패 목록을 불러오지 못했습니다." : undefined}
      onRetry={list.retry}
    />
  );
}

function Detail({ access, signature }: { access: MapAccess; signature: string }) {
  const detail = useOpsQuery(["failure", signature], async signal => {
    const { data, meta } = await mapOps.read<OpsFailureSignature>(signal, "/failures/" + encodeURIComponent(signature));
    if (data.signature !== signature) throw new Error("실패 서명이 일치하지 않습니다.");
    return { data: visibleFailure(access, data), meta };
  });
  const controls = useMapControls(access, detail.refresh);
  return (
    <>
      <a className="text-sm" href={MAP_FAILURES_HREF}>실패 알림 목록</a>
      <FailureSignatureDetail
        {...controls}
        data={detail.data?.data ?? null} meta={detail.data?.meta}
        links={{ run: access.capabilities.has("dagster") ? mapRunHref : undefined }}
        loading={detail.loading} error={detail.failed ? "실패 상세를 불러오지 못했습니다." : undefined}
        onRetry={detail.retry}
      />
    </>
  );
}

export function MapFailures({ signature }: { signature?: string | string[] }) {
  const access = useMapAccess();
  if (!access?.capabilities.has("failures")) return <OpsListError message="실패 알림 조회 권한을 확인하세요." />;
  if (signature === undefined) return <Inbox access={access} />;
  if (typeof signature !== "string" || !/^[a-zA-Z0-9_:-][a-zA-Z0-9_.:@-]{0,511}$/.test(signature)) {
    return <OpsListError message="실패 서명을 확인하세요." />;
  }
  return <Detail key={signature} access={access} signature={signature} />;
}
