import { formatBytes as formatOpsBytes } from "@kor-travel/ui/ops";

export function formatBytes(bytes: number | null | undefined): string {
  return formatOpsBytes(bytes, { base: 1024, digits: 0 });
}
