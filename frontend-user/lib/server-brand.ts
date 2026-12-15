import { cache } from "react";
import { headers } from "next/headers";
import type { Metadata } from "next";
import type { Branding } from "./branding-context";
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

/** The admin whose custom domain this request is on; null on the platform host. */
export const getHostBrand = cache(async (): Promise<HostBrand | null> => {
  const h = headers();
  const host = (h.get("x-forwarded-host") || h.get("host") || "")
    .split(",")[0]
    .split(":")[0]
    .trim()
    .toLowerCase();
  if (!host || PLATFORM.test(host) || !API_BASE) return null;
  try {
    const r = await fetch(`${API_BASE}/api/v1/branding/by-domain?domain=${encodeURIComponent(host)}`, {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(3000),
    });
    if (!r.ok) return null;
    const d = (await r.json())?.data as Branding | null;
    const name = d?.brand_name?.trim();
    return d && name ? { ...d, brand_name: name, host: host.replace(/^www\./, "") } : null;
  } catch {
    return null;
  }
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
    const b = await getHostBrand();
    return b ? wlMetadata(meta, b) : meta;
  };
}
