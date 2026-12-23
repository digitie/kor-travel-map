import { adminDocumentTitle } from "@/lib/admin-nav";

import { CollectionsClient } from "./collections-client";

export const metadata = { title: adminDocumentTitle("/ops/collections", "수집 주기") };

export default function CollectionsPage() {
  return <CollectionsClient view={{ name: "list" }} />;
}
