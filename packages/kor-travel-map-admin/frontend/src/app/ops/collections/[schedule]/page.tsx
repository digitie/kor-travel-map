import { notFound } from "next/navigation";

import { adminSubpageDocumentTitle, MAP_COLLECTIONS_HREF } from "@/lib/admin-nav";

import { CollectionsClient } from "../collections-client";

export const metadata = { title: adminSubpageDocumentTitle(`${MAP_COLLECTIONS_HREF}/detail`) };

export default async function CollectionPage({ params }: {
  params: Promise<{ schedule: string }>;
}) {
  const { schedule } = await params;
  if (!/^[a-z0-9_]{1,128}$/.test(schedule)) notFound();
  return <CollectionsClient view={{ name: "detail", schedule }} />;
}
