import { createPasswordRotation } from "@kor-travel/ui/admin-password-rotation";
import { isStrongSessionSecret } from "@kor-travel/ui/admin-session";
import { adminUsernameFromEnv, type LoginVerification } from "./auth";

export function adminPasswordRotation(env: Record<string, string | undefined> = process.env) {
  return createPasswordRotation({
    path: env.KOR_TRAVEL_MAP_UI_PASSWORD_DB,
    actor: adminUsernameFromEnv(env),
    bootstrapHash: env.KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH?.trim(),
  });
}

export async function verifyAdminLogin(
  input: { username: string; password: string },
  env: Record<string, string | undefined> = process.env,
): Promise<LoginVerification> {
  if (!isStrongSessionSecret(env.KOR_TRAVEL_MAP_UI_SESSION_SECRET?.trim()) ||
      (env.KOR_TRAVEL_MAP_UI_PASSWORD_DB === undefined && !env.KOR_TRAVEL_MAP_UI_ADMIN_PASSWORD_HASH?.trim())) {
    return "misconfigured";
  }
  try {
    const valid = await adminPasswordRotation(env).verify(input.password);
    return input.username.trim() === adminUsernameFromEnv(env) && valid ? "ok" : "invalid";
  } catch {
    return "misconfigured";
  }
}
