import { sessionRoles } from "@/lib/admin-roles";
import type { NextRequest } from "next/server";
import { adminPasswordRotation } from "@/lib/password-rotation";
import { requestHasValidSession, requestHasSameOrigin } from "@/lib/auth";

export const runtime = "nodejs";

async function handle(request: NextRequest) {
  const authenticatedSession = await requestHasValidSession(request);
  if (authenticatedSession && !sessionRoles()?.includes("admin")) {
    return Response.json({ error: "FORBIDDEN" }, { status: 403, headers: { "cache-control": "no-store" } });
  }
  return adminPasswordRotation().handle(
    request,
    authenticatedSession,
    Boolean(request.headers.get("origin")?.trim()) && requestHasSameOrigin(request),
  );
}

export { handle as GET, handle as POST };
