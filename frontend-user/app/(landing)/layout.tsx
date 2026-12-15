import type { Metadata } from "next";
import { branded } from "@/lib/server-brand";

const metadata: Metadata = {
  // absolute: skip the root "%s · <brand>" template (the name is already here).
  title: { absolute: "Hindenburg India — Trade Every Indian Market" },
  description:
    "Equity, F&O, commodities and currency on one account. Flat ₹20 per order, zero brokerage on delivery, transparent margin and sub-50ms fills.",
};

export default function LandingLayout({ children }: { children: React.ReactNode }) {
  return <>{children}</>;
}

export const generateMetadata = branded(metadata);
