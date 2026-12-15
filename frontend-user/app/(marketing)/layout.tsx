import type { Metadata } from "next";
import { branded } from "@/lib/server-brand";
import { MarketingNav } from "@/components/marketing/MarketingNav";
import { MarketingFooter } from "@/components/marketing/MarketingFooter";

const metadata: Metadata = {
  title: "Hindenburg India — Trade Equity, F&O, Commodities & IPOs on NSE, BSE & MCX",
  description:
    "A SEBI-registered stock broker for Indian markets. Trade Equity, F&O, Commodities, IPOs and Mutual Funds with transparent pricing and a modern platform.",
};

export default function MarketingLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // `mp-scope` activates the locked Hindenburg India marketing palette (light
  // default + dark sections) without touching the trading app's tokens.
  return (
    <div className="mp-scope flex min-h-screen flex-col overflow-x-hidden bg-mp-bg text-mp-text">
      <MarketingNav />
      <main className="flex-1">{children}</main>
      <MarketingFooter />
    </div>
  );
}

export const generateMetadata = branded(metadata);
