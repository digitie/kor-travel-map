import type { Metadata } from "next";

import { MapOpsSession } from "@/components/map-ops-session";
import { adminDocumentTitle } from "@/lib/admin-nav";

import { AdminSettingsClient } from "../settings-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/settings/audit", "로그인·관리자 감사"),
};

export default function AdminSettingsPage() {
  return <MapOpsSession clearOnFocus><AdminSettingsClient title="로그인·관리자 감사" view="audit" /></MapOpsSession>;
}
