import type { Metadata } from "next";

import { MapOpsSession } from "@/components/map-ops-session";
import { adminDocumentTitle } from "@/lib/admin-nav";

import { AdminSettingsClient } from "./settings-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/settings", "설정"),
};

export default function AdminSettingsPage() {
  return <MapOpsSession clearOnFocus><AdminSettingsClient title="설정" /></MapOpsSession>;
}
