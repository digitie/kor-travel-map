import type { Metadata } from "next";

import { adminDocumentTitle } from "@/lib/admin-nav";

import { ResourcesClient } from "./resources-client";

export const metadata: Metadata = {
  title: adminDocumentTitle("/ops/resources", "자원·실시간 지표"),
};

export default function ResourcesPage() {
  return <ResourcesClient />;
}
