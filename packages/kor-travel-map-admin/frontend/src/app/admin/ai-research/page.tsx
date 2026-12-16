import type { Metadata } from "next";
import { adminDocumentTitle } from "@/lib/admin-nav";
import { ResearchClient } from "./research-client";
export const metadata: Metadata = {
  title: adminDocumentTitle("/admin/ai-research", "AI 장소 조사"),
};
export default function ResearchPage() {
  return <ResearchClient />;
}
