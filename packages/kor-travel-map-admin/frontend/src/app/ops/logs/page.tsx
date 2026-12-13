// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench · design-system: design.md · designed-as-app
import { opsNavLabel } from "@kor-travel/ui/ops";
import { Suspense } from "react";
import type { Metadata } from "next";

import { adminDocumentTitle } from "@/lib/admin-nav";

import { LogsClient } from "./logs-client";

export async function generateMetadata({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const params = await searchParams;
  const tab = Array.isArray(params.tab) ? params.tab[0] : params.tab;
  return {
    title: adminDocumentTitle(
      "/ops/logs",
      opsNavLabel(tab === "api" ? "calls" : "logs"),
    ),
    description: "system log와 API call log 조회 화면",
  };
}

function firstParam(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

export default async function LogsPage({
  searchParams,
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = (await searchParams) ?? {};
  return (
    <Suspense fallback={<p role="status">로그 불러오는 중</p>}>
      <LogsClient
        initialLevel={firstParam(params.level)}
        initialTab={firstParam(params.tab)}
      />
    </Suspense>
  );
}
