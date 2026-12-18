import type { Metadata } from "next";

import { MapControlSession } from "@/components/map-ops-controls";
import { adminDocumentTitle } from "@/lib/admin-nav";

import { Suspense } from "react";

import { FreshnessClient } from "./freshness-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/ops/datasets", "데이터셋 신선도"),
};

/**
 * `/ops/datasets` — 데이터셋 신선도(공용 `DatasetFreshness`·`DatasetDetail`, parity §3.3).
 *
 * 딥링크: `?dataset=<dataset_key>&panel=history|policy|preview`(옛 `?provider_dataset_id=&sync_scope=&
 * operation_key=`도 연다). URL query가 정본이고 client가 `useSearchParams`로 동기화한다.
 */
export default function OpsDatasetsPage() {
  return (
    <Suspense>
      <MapControlSession>
        <FreshnessClient />
      </MapControlSession>
    </Suspense>
  );
}
