import { adminSubpageDocumentTitle, MAP_COLLECTIONS_HREF } from "@/lib/admin-nav";

import { CollectionsClient } from "../collections-client";

export const metadata = { title: adminSubpageDocumentTitle(`${MAP_COLLECTIONS_HREF}/load`) };

export default function CollectionLoadPage() {
  return <CollectionsClient view={{ name: "load" }} />;
}
