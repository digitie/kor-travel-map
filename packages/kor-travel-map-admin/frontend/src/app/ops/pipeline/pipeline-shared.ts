import type { ExecutionKind } from "@/api/pipeline";

/** URL `?execution=<kind>:<id>` → 선택한 작업(`import_job`·`update_request`). 형식이 틀리면 null. */
export function parseExecutionParam(
  value: string | undefined,
): { kind: ExecutionKind; id: string } | null {
  if (!value) {
    return null;
  }
  const separator = value.indexOf(":");
  if (separator <= 0) {
    return null;
  }
  const kind = value.slice(0, separator);
  const id = value.slice(separator + 1);
  if ((kind !== "import_job" && kind !== "update_request") || !id) {
    return null;
  }
  return { kind, id };
}
