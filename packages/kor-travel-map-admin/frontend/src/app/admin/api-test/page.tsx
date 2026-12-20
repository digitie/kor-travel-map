import type { Metadata } from "next";

import { adminDocumentTitle } from "@/lib/admin-nav";

import { ApiTestClient } from "./api-test-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/api-test", "API 점검"),
};

export default function ApiTestPage() {
  return <ApiTestClient />;
}
