import type { Metadata } from "next";
import { Archivo } from "next/font/google";
import BaselineLanding from "@/components/baseline/BaselineLanding";
import BrandSite from "@/components/brand-site/BrandSite";
import { API_URL } from "@/lib/constants";
import { getHostBrand } from "@/lib/server-brand";

/**
 * Homepage — the Baseline design template, built as real App Router
 * components under components/baseline/.
 *
 * The Hindenburg India trading landing page lives at /trading.
 *
 * Custom domains in OWN_SITE_HOSTS (www stripped) get their own landing page
 * instead (components/brand-site/BrandSite.tsx).
 */
const OWN_SITE_HOSTS = new Set(["xyztrade.in"]);

const archivo = Archivo({ subsets: ["latin"], axes: ["wdth"], display: "swap", variable: "--font-bs" });

async function ownSiteBrand() {
  const b = await getHostBrand();
  return b && OWN_SITE_HOSTS.has(b.host) ? b : null;
}

export async function generateMetadata(): Promise<Metadata> {
  const b = await ownSiteBrand();
  if (!b) return {};
  return {
    title: { absolute: `${b.brand_name}: trade NSE, BSE and MCX from one account` },
    description:
      "Trade stocks, futures & options and commodities with live prices. Try a free demo with ₹50,00,000 virtual money, no KYC needed.",
  };
}

export default async function Home() {
  const b = await ownSiteBrand();
  if (b) {
    return (
      <BrandSite
        brand={b.brand_name}
        logoUrl={b.logo_url ? `${API_URL}${b.logo_url}` : null}
        className={archivo.variable}
      />
    );
  }
  return <BaselineLanding />;
}
