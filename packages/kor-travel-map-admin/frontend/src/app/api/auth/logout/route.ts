import { createAdminLogoutHandler } from "@kor-travel/ui/admin-auth";

import { adminAuth } from "@/lib/admin-login";

export const POST = createAdminLogoutHandler(adminAuth);
