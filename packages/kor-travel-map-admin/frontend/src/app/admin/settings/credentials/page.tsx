import type { Metadata } from "next";

import { adminDocumentTitle } from "@/lib/admin-nav";

import { AdminSettingsClient } from "../settings-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/settings/credentials", "비밀번호·키"),
};

export default function AdminSettingsPage() {
  return <AdminSettingsClient title="비밀번호·키" view="credentials" />;
}
