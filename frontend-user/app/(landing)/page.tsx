import type { Metadata } from "next";
import BaselineLanding from "@/components/baseline/BaselineLanding";
import BrandSite from "@/components/brand-site/BrandSite";
import { archivo } from "@/components/brand-site/font";
import { getOwnSite } from "@/lib/server-brand";

/**
 * Homepage — the Baseline design template, built as real App Router
 * components under components/baseline/.
 *
 * The Hindenburg India trading landing page lives at /trading.
 *
 * Custom domains with their own website (lib/own-site.ts) get its home
 * page instead (components/brand-site/BrandSite.tsx).
 */

export async function generateMetadata(): Promise<Metadata> {
  const site = await getOwnSite();
  if (!site) return {};
  return {
    title: { absolute: `${site.brand}: trade NSE, BSE and MCX from one account` },
    description:
      "Trade stocks, futures & options and commodities with live prices. Try a free demo with ₹50,00,000 virtual money, no KYC needed.",
  };
}

export default async function Home() {
  const site = await getOwnSite();
  if (site) return <BrandSite brand={site.brand} logoUrl={site.logoUrl} className={archivo.variable} />;
  return <BaselineLanding />;
}
