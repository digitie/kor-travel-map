import { OPS_COLLECTIONS_LABEL } from "@kor-travel/ui/ops";

import { adminDocumentTitle } from "@/lib/admin-nav";

import { CollectionsClient } from "./collections-client";

export const metadata = { title: adminDocumentTitle("/ops/collections", OPS_COLLECTIONS_LABEL) };

export default function CollectionsPage() {
  return <CollectionsClient view={{ name: "list" }} />;
}
