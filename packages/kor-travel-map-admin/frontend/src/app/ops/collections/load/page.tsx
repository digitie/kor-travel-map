import { adminDocumentTitle, MAP_COLLECTIONS_HREF } from "@/lib/admin-nav";

import { CollectionsClient } from "../collections-client";

export const metadata = { title: adminDocumentTitle(MAP_COLLECTIONS_HREF, "수집 부하") };

export default function CollectionLoadPage() {
  return <CollectionsClient view={{ name: "load" }} />;
}
