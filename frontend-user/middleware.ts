import { NextResponse, type NextRequest } from "next/server";
import { API_URL } from "@/lib/constants";
import { OWN_SITE_HOSTS, isOwnSitePage } from "@/lib/own-site";

// Login-only white-label sites (admin's "Signup & demo on your site" = OFF):
// send "/", /register and /demo straight to /login on the server, so the
// platform landing page never flashes before the client-side check runs.
const PLATFORM = /^(www\.)?hindenburgindia\.live$|^localhost$|^127\.0\.0\.1$/;
const TTL_MS = 60_000;
const signupOn = new Map<string, { on: boolean; at: number }>();

async function isSignupOn(host: string): Promise<boolean> {
  const hit = signupOn.get(host);
  if (hit && Date.now() - hit.at < TTL_MS) return hit.on;
  let on = true; // unknown / unreachable → behave as before
  try {
    const r = await fetch(`${API_URL}/api/v1/branding/by-domain?domain=${encodeURIComponent(host)}`, {
      cache: "no-store",
    });
    if (r.ok) on = (await r.json())?.data?.signup_enabled !== false;
  } catch {
    /* keep default */
  }
  signupOn.set(host, { on, at: Date.now() });
  return on;
}

const SIGNUP_PATHS = /^\/(register|demo)?(\/|$)/;

export async function middleware(req: NextRequest) {
  const host = (req.headers.get("host") || "").split(":")[0].toLowerCase();
  if (!host || PLATFORM.test(host)) {
    // A platform link an admin shares names them as ?ref=: hand it to the
    // server so the page <head> (the WhatsApp / Telegram preview) shows that
    // admin's brand - lib/server-brand.ts getMetaBrand.
    const h = new Headers(req.headers);
    h.delete("x-brand-ref");
    const ref = req.nextUrl.searchParams.get("ref");
    if (ref) h.set("x-brand-ref", ref);
    return NextResponse.next({ request: { headers: h } });
  }
  // Domains with their own website: /markets, /platform, /about, /contact
  // are its pages (app/site/[slug]), not the platform's.
  const page = req.nextUrl.pathname.slice(1);
  if (OWN_SITE_HOSTS.has(host.replace(/^www\./, "")) && isOwnSitePage(page)) {
    const url = req.nextUrl.clone();
    url.pathname = `/site/${page}`;
    return NextResponse.rewrite(url);
  }
  if (!SIGNUP_PATHS.test(req.nextUrl.pathname) || (await isSignupOn(host))) return NextResponse.next();
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  return NextResponse.redirect(url);
}

export const config = {
  matcher: [
    "/",
    "/register/:path*",
    "/demo/:path*",
    "/login/:path*",
    "/download/:path*",
    "/markets",
    "/platform",
    "/about",
    "/contact",
  ],
};
