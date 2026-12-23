import { createAdminLoginHandler, PasswordMisconfiguredError } from "@kor-travel/ui/admin-auth";
import { createAdminLoginLimit } from "@kor-travel/ui/admin-login-limit";
import { isAdminPasswordHash } from "@kor-travel/ui/admin-password";

import { adminAuth } from "@/lib/admin-login";
import {
  adminPasswordRotation,
  bootstrapPasswordHash,
  sanitizeLocalPath,
  SESSION_AUDIENCE,
} from "@/lib/auth";

/** 저장소가 받는 반복 횟수의 상한과 같다. */
const MAX_ITERATIONS = 0xffff_ffff;

export const POST = createAdminLoginHandler({
  ...adminAuth,
  sanitizeNext: sanitizeLocalPath,
  limit: createAdminLoginLimit({ key: SESSION_AUDIENCE }),
  verifyPassword: async (password) => {
    if (
      process.env.KOR_TRAVEL_MAP_UI_PASSWORD_DB === undefined &&
      !isAdminPasswordHash(bootstrapPasswordHash() ?? "", MAX_ITERATIONS)
    ) {
      throw new PasswordMisconfiguredError();
    }
    return adminPasswordRotation().verify(password);
  },
});
