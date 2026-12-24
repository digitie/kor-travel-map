import { createAdminPasswordHandler } from "@kor-travel/ui/admin-auth";

import { adminAccounts, adminSession, originOptions } from "@/lib/auth";

export const runtime = "nodejs";

const handle = createAdminPasswordHandler({
  session: adminSession,
  origin: originOptions,
  canChangePassword: (username) => adminAccounts().password.canChangePassword(username),
  rotation: (username) => adminAccounts().password.rotation(username),
});

export { handle as GET, handle as POST };
