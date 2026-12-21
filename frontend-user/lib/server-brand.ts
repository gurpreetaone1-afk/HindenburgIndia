import { cache } from "react";
import { headers } from "next/headers";
import type { Metadata } from "next";
import type { Branding } from "./branding-context";
import { API_URL } from "./constants";
import { OWN_SITE_HOSTS } from "./own-site";
import { whiteLabelFix } from "./white-label-text";

/**
 * Server-side white-label for an admin's custom domain. The page <head>
 * (title, description, app name, favicon) is what Google, Safari history and
 * link previews read before any JS runs, so it has to be branded on the
 * server — the client pass in lib/white-label-text.ts comes too late for them.
 */

const API_BASE = (process.env.API_INTERNAL_URL || process.env.NEXT_PUBLIC_API_URL || "").replace(/\/+$/, "");
// Same hosts as middleware.ts and the wl-pending script in app/layout.tsx.
const PLATFORM = /^(www\.)?hindenburgindia\.live$|^localhost$|^127\.0\.0\.1$|\.(vercel|netlify|fly)\.(app|dev)$/;

export type HostBrand = Branding & { brand_name: string; host: string };

async function fetchBranding(path: string): Promise<Branding | null> {
  if (!API_BASE) return null;
  try {
    const r = await fetch(`${API_BASE}/api/v1/branding/${path}`, {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(3000),
    });
    return r.ok ? (((await r.json())?.data as Branding | null) ?? null) : null;
  } catch {
    return null;
  }
}

/** The admin whose custom domain this request is on; null on the platform host. */
export const getHostBrand = cache(async (): Promise<HostBrand | null> => {
  const h = headers();
  const host = (h.get("x-forwarded-host") || h.get("host") || "")
    .split(",")[0]
    .split(":")[0]
    .trim()
    .toLowerCase();
  if (!host || PLATFORM.test(host)) return null;
  const d = await fetchBranding(`by-domain?domain=${encodeURIComponent(host)}`);
  const name = d?.brand_name?.trim();
  return d && name ? { ...d, brand_name: name, host: host.replace(/^www\./, "") } : null;
});

/** Brand name + absolute logo URL when this request is on a custom domain
 *  that has its own website (lib/own-site.ts); null everywhere else. */
export async function getOwnSite(): Promise<{ brand: string; logoUrl: string | null } | null> {
  const b = await getHostBrand();
  if (!b || !OWN_SITE_HOSTS.has(b.host)) return null;
  return { brand: b.brand_name, logoUrl: b.logo_url ? `${API_URL}${b.logo_url}` : null };
}

/** For the page <head> only — what WhatsApp / Telegram link previews read:
 *  the custom domain's brand, else (platform host) the admin a shared link
 *  names with ?ref=, passed on by middleware.ts as x-brand-ref.
 *  brand_name "" = that admin has not set a brand name yet. */
export const getMetaBrand = cache(async (): Promise<HostBrand | null> => {
  const own = await getHostBrand();
  if (own) return own;
  const ref = (headers().get("x-brand-ref") || "").trim();
  const d = ref ? await fetchBranding(`by-code/${encodeURIComponent(ref)}`) : null;
  return d ? { ...d, brand_name: d.brand_name?.trim() || "", host: "hindenburgindia.live" } : null;
});

function fixDeep<T>(v: T, b: HostBrand): T {
  if (typeof v === "string") return whiteLabelFix(v, b.brand_name, b.host) as T;
  if (Array.isArray(v)) return v.map((x) => fixDeep(x, b)) as T;
  if (v && typeof v === "object" && Object.getPrototypeOf(v) === Object.prototype) {
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, fixDeep(x, b)])) as T;
  }
  return v;
}

/** `meta` with the platform name swapped for the tenant's. */
export function wlMetadata(meta: Metadata, b: HostBrand): Metadata {
  return fixDeep(meta, b);
}

/** `export const generateMetadata = branded(metadata)` — a page's static
 *  metadata, white-labelled when served on an admin's custom domain. */
export function branded(meta: Metadata) {
  return async (): Promise<Metadata> => {
    const b = await getMetaBrand();
    return b?.brand_name ? wlMetadata(meta, b) : meta;
  };
}
