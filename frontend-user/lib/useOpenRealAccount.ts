"use client";

import { useCallback } from "react";
import { useBranding } from "@/lib/branding-context";
import { useAuthStore } from "@/stores/authStore";

/**
 * Demo → real account. Signs the shared demo session out first (tokens +
 * persisted query cache), then opens /register on the SAME host with a full
 * reload: an admin's own domain keeps its signup attribution (Register sends
 * the domain admin's code; the API also keys off the Origin host), and the new
 * account never paints the demo's cached balance / positions.
 *
 * `signupOn` is false on login-only admin sites (signup disabled), where the
 * button must not offer a register page that redirects back to login.
 */
export function useOpenRealAccount(): { signupOn: boolean; openRealAccount: () => Promise<void> } {
  const logout = useAuthStore((s) => s.logout);
  const { branding } = useBranding();
  const signupOn = branding?.signup_enabled !== false;
  const openRealAccount = useCallback(async () => {
    try {
      await logout();
    } finally {
      window.location.href = "/register";
    }
  }, [logout]);
  return { signupOn, openRealAccount };
}
