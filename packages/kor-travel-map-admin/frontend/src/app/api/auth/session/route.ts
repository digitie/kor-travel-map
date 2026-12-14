import type { NextRequest } from "next/server";

import { requestHasValidSession } from "@/lib/auth";

export async function GET(request: NextRequest) {
  const valid = await requestHasValidSession(request);
  return new Response(null, {
    status: valid ? 204 : 401,
    headers: { "Cache-Control": "no-store" },
  });
}
