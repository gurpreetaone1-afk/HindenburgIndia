import type { Metadata } from "next";
import { notFound } from "next/navigation";
import BrandPage from "@/components/brand-site/BrandPages";
import { archivo } from "@/components/brand-site/font";
import { isOwnSitePage, type OwnSitePage } from "@/lib/own-site";
import { getOwnSite } from "@/lib/server-brand";

/**
 * Inner pages of an admin's own website (lib/own-site.ts). middleware.ts
 * rewrites /markets, /platform, /about and /contact on those domains to
 * here; on any other host this route is a 404.
 */

const META: Record<OwnSitePage, (brand: string) => Metadata> = {
  markets: (b) => ({
    title: { absolute: `Markets and trading hours | ${b}` },
    description: "Trade NSE and BSE stocks, index and stock F&O, and MCX commodities with live prices on one account.",
  }),
  platform: (b) => ({
    title: { absolute: `Trading platform on web and mobile | ${b}` },
    description: "Instant market orders, limit and stop-loss orders, charts, option chain, price alerts, ledger and reports.",
  }),
  about: (b) => ({
    title: { absolute: `About | ${b}` },
    description: `${b} is an online trading platform for NSE, BSE and MCX on web and mobile.`,
  }),
  contact: (b) => ({
    title: { absolute: `Contact | ${b}` },
    description: `How to reach ${b}: Support inside your account, registration and the free demo.`,
  }),
};

export async function generateMetadata({ params }: { params: { slug: string } }): Promise<Metadata> {
  const site = await getOwnSite();
  return site && isOwnSitePage(params.slug) ? META[params.slug](site.brand) : {};
}

export default async function OwnSitePageRoute({ params }: { params: { slug: string } }) {
  const site = await getOwnSite();
  if (!site || !isOwnSitePage(params.slug)) notFound();
  return <BrandPage page={params.slug} brand={site.brand} logoUrl={site.logoUrl} className={archivo.variable} />;
}
