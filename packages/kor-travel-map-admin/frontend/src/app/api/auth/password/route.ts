import { createAdminPasswordHandler } from "@kor-travel/ui/admin-auth";

import { sessionRoles } from "@/lib/admin-roles";
import { adminPasswordRotation, adminSession, originOptions } from "@/lib/auth";

export const runtime = "nodejs";

const handle = createAdminPasswordHandler({
  session: adminSession,
  origin: originOptions,
  canChangePassword: () => sessionRoles()?.includes("admin") ?? false,
  rotation: adminPasswordRotation,
});

export { handle as GET, handle as POST };
