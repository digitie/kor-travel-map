import type { Metadata } from "next";

import { MapOpsSession } from "@/components/map-ops-session";
import { adminDocumentTitle } from "@/lib/admin-nav";

import { AccountsPanel } from "../accounts-panel";
import { AdminSettingsClient } from "../settings-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/settings/credentials", "비밀번호·키"),
};

export default function AdminSettingsPage() {
  return (
    <>
      <AccountsPanel />
      <MapOpsSession clearOnFocus><AdminSettingsClient title="비밀번호·키" view="credentials" /></MapOpsSession>
    </>
  );
}
