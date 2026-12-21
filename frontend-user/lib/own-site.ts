/** Custom domains (www stripped) that have their own website
 *  (components/brand-site) instead of the platform landing pages. */
export const OWN_SITE_HOSTS = new Set(["xyztrade.in"]);

/** Inner pages of that website, served at /<slug> on those hosts —
 *  middleware.ts rewrites them to app/site/[slug]. */
export const OWN_SITE_PAGES = ["markets", "platform", "about", "contact"] as const;
export type OwnSitePage = (typeof OWN_SITE_PAGES)[number];

export const isOwnSitePage = (s: string): s is OwnSitePage => (OWN_SITE_PAGES as readonly string[]).includes(s);
