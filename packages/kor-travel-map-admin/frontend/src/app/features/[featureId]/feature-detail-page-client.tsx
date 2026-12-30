"use client";
// Hallmark · genre: editorial-utilitarian · macrostructure: Rail-Workbench (detail) · design-system: design.md · designed-as-app

import { ArrowLeftIcon, DatabaseIcon, PencilIcon } from "lucide-react";
import Link from "next/link";

import { AdminShell } from "@/components/admin-shell";
import { ShellActionLabel } from "@/components/shell-action-label";
import { FeatureDetailView } from "@/components/feature-detail-view";
import { buttonVariants } from "@/components/ui/button-variants";
import { cn } from "@kor-travel/ui/utils";

/**
 * Feature 상세 라우트 — detail 변형(design.md §Macrostructure): 헤더 밴드(primary 1 `수정` +
 * secondary 2) → 본문은 FeatureDetailView(flush 섹션 + 우측 rail).
 */
export function FeatureDetailPageClient({ featureId }: { featureId: string }) {
  return (
    <AdminShell
      actions={
        <>
          <Link className={cn(buttonVariants({ variant: "outline" }))} href="/features">
            <ArrowLeftIcon data-icon="inline-start" />
            <ShellActionLabel>지도</ShellActionLabel>
          </Link>
          <Link
            className={cn(buttonVariants({ variant: "outline" }))}
            href="/admin/features"
          >
            <DatabaseIcon data-icon="inline-start" />
            <ShellActionLabel>Feature 목록</ShellActionLabel>
          </Link>
          <Link
            className={cn(buttonVariants({ variant: "default" }))}
            href={`/admin/features?feature_id=${encodeURIComponent(featureId)}`}
          >
            <PencilIcon data-icon="inline-start" />
            <ShellActionLabel>수정</ShellActionLabel>
          </Link>
        </>
      }
      description={featureId}
      title="Feature 상세"
    >
      <FeatureDetailView featureId={featureId} />
    </AdminShell>
  );
}
