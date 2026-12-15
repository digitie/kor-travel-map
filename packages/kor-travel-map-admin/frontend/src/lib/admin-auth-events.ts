import { createAdminLogoutController, createOpsSessionEvents } from "@kor-travel/ui/ops";

const logoutEvents = createOpsSessionEvents("ktm:admin-logout");

export const {
  begin: beginAdminLogout,
  cancel: cancelPendingAdminLogout,
  isPending: isAdminLogoutPending,
} = createAdminLogoutController();

export const publishAdminLogout = logoutEvents.logout;
export const subscribeAdminLogout = logoutEvents.subscribe;
