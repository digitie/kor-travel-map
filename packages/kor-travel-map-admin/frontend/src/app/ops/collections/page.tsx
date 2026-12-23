import { adminDocumentTitle, MAP_COLLECTIONS_HREF } from "@/lib/admin-nav";

import { CollectionsClient } from "./collections-client";

export const metadata = { title: adminDocumentTitle(MAP_COLLECTIONS_HREF, "수집 주기") };

export default function CollectionsPage() {
  return <CollectionsClient view={{ name: "list" }} />;
}
