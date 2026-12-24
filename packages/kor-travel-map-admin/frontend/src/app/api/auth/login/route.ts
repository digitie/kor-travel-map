import { createAdminLoginHandler } from "@kor-travel/ui/admin-auth";

import { adminAuth } from "@/lib/admin-login";
import { adminAccounts, loginLimit, sanitizeLocalPath } from "@/lib/auth";

export const POST = createAdminLoginHandler({
  ...adminAuth,
  multipleAccounts: true,
  sanitizeNext: sanitizeLocalPath,
  limit: loginLimit,
  verifyPassword: (password, username) => adminAccounts().login.verifyPassword(password, username),
  onLogin: (username) => adminAccounts().login.onLogin(username),
});
