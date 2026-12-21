"use client";

// Port of apk src/features/trade/components/TopBar.tsx: search pill +
// "Funds" and "Profile" stacked tiles (48 px tall, radius 14).

import type { ReactNode } from "react";
import Link from "next/link";
import { IoFlaskOutline, IoSearch, IoWalletOutline, IoPersonOutline } from "react-icons/io5";
import { useOpenRealAccount } from "@/lib/useOpenRealAccount";
import { useAuthStore } from "@/stores/authStore";

function StackedTile({ icon, label, href, badge }: { icon: ReactNode; label: string; href: string; badge?: boolean }) {
  return (
    <Link
      href={href}
      className="relative flex h-12 min-w-[62px] flex-col items-center justify-center rounded-[14px] border border-apk-border bg-apk-elevated px-3 text-apk-text"
    >
      {badge ? <span className="absolute right-2.5 top-[7px] size-[7px] rounded-full bg-apk-sell" /> : null}
      {icon}
      <span className="mt-0.5 text-[10px] font-medium text-apk-muted">{label}</span>
    </Link>
  );
}

/** Demo accounts: say so, and offer Register (signs the demo out, then
 *  /register on the same host — see useOpenRealAccount). */
function DemoStrip() {
  const user = useAuthStore((s) => s.user);
  const { signupOn, openRealAccount } = useOpenRealAccount();
  if (!user?.is_demo) return null;
  return (
    <div className="mb-2 flex items-center gap-2.5 rounded-[14px] border border-apk-warn/30 bg-apk-warn/10 px-3 py-2">
      <IoFlaskOutline size={18} className="shrink-0 text-apk-warn" />
      <div className="min-w-0 flex-1 leading-tight">
        <div className="truncate text-[13px] font-semibold text-apk-text">Demo ID {user.user_code}</div>
        <div className="text-[11px] text-apk-muted">Trading with virtual money</div>
      </div>
      {signupOn ? (
        <button
          type="button"
          onClick={openRealAccount}
          className="shrink-0 rounded-[10px] bg-gradient-to-br from-apk-grad-from via-apk-grad-via to-apk-grad-to px-4 py-2 text-[13px] font-semibold text-white"
        >
          Register
        </button>
      ) : null}
    </div>
  );
}

export function ApkTopBar({ onSearch, hasProfileBadge }: { onSearch: () => void; hasProfileBadge?: boolean }) {
  return (
    <div className="py-2">
      <DemoStrip />
      <div className="flex items-center">
        <button
          type="button"
          onClick={onSearch}
          className="mr-2 flex h-12 flex-1 items-center rounded-[14px] border border-apk-border bg-apk-elevated px-3.5 text-left"
        >
          <IoSearch size={16} className="text-apk-muted" />
          <span className="ml-2 text-[13px] text-apk-text">
            Search <span className="text-apk-dim">options</span>
          </span>
        </button>
        <div className="mr-2">
          <StackedTile icon={<IoWalletOutline size={16} />} label="Funds" href="/wallet" />
        </div>
        <StackedTile icon={<IoPersonOutline size={14} />} label="Profile" href="/profile" badge={hasProfileBadge} />
      </div>
    </div>
  );
}
