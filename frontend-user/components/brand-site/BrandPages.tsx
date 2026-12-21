"use client";

// Inner pages of the own-site website (lib/own-site.ts OWN_SITE_PAGES),
// served at /markets, /platform, /about and /contact on those domains.

import Link from "next/link";
import type { ReactNode } from "react";
import { motion } from "framer-motion";
import {
  BellRing,
  BookOpenText,
  ChartLine,
  FileText,
  Headset,
  Layers,
  Monitor,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  Timer,
  Wallet,
  Zap,
} from "lucide-react";
import type { OwnSitePage } from "@/lib/own-site";
import {
  BOARD,
  CtaBand,
  EASE,
  Faq,
  LiveBoard,
  Shell,
  SiteFooter,
  SiteHeader,
  Stats,
  TradeNowButton,
  focus,
  useLiveQuotes,
  useSite,
} from "./kit";

function PageHero({ title, lead }: { title: string; lead: string }) {
  return (
    <section className="relative overflow-hidden border-b border-white/10">
      {/* A static slice of the home page's streak field. */}
      <div aria-hidden className="bs-page-streaks pointer-events-none absolute inset-0" />
      <motion.div
        className="relative mx-auto max-w-7xl px-5 pb-20 pt-16 sm:px-8 md:pb-24 md:pt-20"
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.7, ease: EASE }}
      >
        <h1 className="max-w-[16ch] text-[clamp(2.6rem,7vw,5.5rem)] font-medium leading-[0.98] tracking-[-0.04em] text-white">
          {title}
        </h1>
        <p className="mt-6 max-w-[52ch] text-lg leading-relaxed text-[var(--bs-muted)]">{lead}</p>
      </motion.div>
    </section>
  );
}

function H2({ children }: { children: ReactNode }) {
  return <h2 className="text-[clamp(1.9rem,4vw,2.8rem)] font-medium leading-[1.08] tracking-[-0.03em] text-white">{children}</h2>;
}

function Section({ children, panel = false }: { children: ReactNode; panel?: boolean }) {
  return (
    <section className={panel ? "bg-[var(--bs-panel)]" : "border-t border-white/10 first:border-t-0"}>
      <div className="mx-auto max-w-7xl px-5 py-20 sm:px-8">{children}</div>
    </section>
  );
}

/* ── Markets ─────────────────────────────────────────────────────────── */

const SEGMENTS = [
  {
    title: "Stocks",
    where: "NSE and BSE cash market",
    points: [
      "Buy and sell shares listed on NSE and BSE",
      "Trade intraday or carry positions forward",
      "Live price, day high and low on every stock",
    ],
  },
  {
    title: "Futures & options",
    where: "NSE and BSE derivatives",
    points: [
      "Index F&O on NIFTY, BANKNIFTY and SENSEX",
      "Stock futures and options",
      "Option chain with strikes, premiums and expiries",
    ],
  },
  {
    title: "Commodities",
    where: "MCX",
    points: [
      "Gold, silver, copper and other metals",
      "Crude oil and natural gas",
      "Futures and options, open until late evening",
    ],
  },
];

const HOURS = [
  { market: "Stocks", exchange: "NSE, BSE", time: "9:15 am – 3:30 pm" },
  { market: "Futures & options", exchange: "NSE, BSE", time: "9:15 am – 3:30 pm" },
  { market: "Commodities", exchange: "MCX", time: "9:00 am – 11:30 pm or 11:55 pm*" },
];

function Markets() {
  const quotes = useLiveQuotes(BOARD.map((b) => b.token));
  return (
    <>
      <PageHero
        title="Every Indian market on one account."
        lead="Stocks, futures & options and commodities with live prices from NSE, BSE and MCX. One wallet, one login, one set of reports."
      />
      <Section>
        <div className="grid items-center gap-12 md:grid-cols-[1fr_1.1fr]">
          <div>
            <H2>Prices right now.</H2>
            <p className="mt-5 max-w-[46ch] text-lg leading-relaxed text-[var(--bs-muted)]">
              These are the same live prices you trade on. Digits roll as each new price arrives from the exchange.
            </p>
          </div>
          <LiveBoard quotes={quotes} />
        </div>
      </Section>
      <Section panel>
        <H2>What you can trade.</H2>
        <div className="mt-12 grid gap-12 md:grid-cols-3">
          {SEGMENTS.map((s) => (
            <div key={s.title}>
              <h3 className="text-2xl font-semibold text-white">{s.title}</h3>
              <p className="mt-1 text-sm text-[var(--bs-marigold)]">{s.where}</p>
              <ul className="mt-5 space-y-3">
                {s.points.map((p) => (
                  <li key={p} className="flex gap-3 leading-relaxed">
                    <span aria-hidden className="mt-2.5 size-1.5 shrink-0 rounded-full bg-[var(--bs-marigold)]" />
                    {p}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </Section>
      <Section>
        <H2>Trading hours.</H2>
        <div className="mt-10 overflow-x-auto">
          <table className="w-full min-w-[520px] text-left">
            <thead>
              <tr className="border-b border-white/15 text-sm text-[var(--bs-muted)]">
                <th className="py-3 pr-6 font-medium">Market</th>
                <th className="py-3 pr-6 font-medium">Exchange</th>
                <th className="py-3 font-medium">Monday to Friday</th>
              </tr>
            </thead>
            <tbody>
              {HOURS.map((h) => (
                <tr key={h.market} className="border-b border-white/10">
                  <td className="py-4 pr-6 font-semibold text-white">{h.market}</td>
                  <td className="py-4 pr-6">{h.exchange}</td>
                  <td className="bs-cond py-4 text-lg font-semibold tabular-nums">{h.time}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-4 text-sm text-[var(--bs-muted)]">
          *MCX closes at 11:30 pm or 11:55 pm depending on the season. All markets are closed on exchange holidays.
        </p>
      </Section>
    </>
  );
}

/* ── Platform ────────────────────────────────────────────────────────── */

const GROUPS = [
  {
    title: "Place orders",
    items: [
      { icon: Zap, title: "Market orders", body: "Fill straight away at the live price." },
      { icon: SlidersHorizontal, title: "Limit, SL and SL-M", body: "Set a price or a trigger and the order waits for it." },
      { icon: Timer, title: "Live positions", body: "Profit and loss update with every price tick." },
    ],
  },
  {
    title: "Read the market",
    items: [
      { icon: ChartLine, title: "Charts", body: "Live candles for every instrument." },
      { icon: Layers, title: "Option chain", body: "Strikes, premiums and expiries side by side." },
      { icon: BellRing, title: "Price alerts", body: "A notification when a price crosses your level." },
    ],
  },
  {
    title: "Track your money",
    items: [
      { icon: Wallet, title: "Wallet", body: "Deposits and withdrawals with their status." },
      { icon: BookOpenText, title: "Ledger", body: "Every trade, charge and payment in order." },
      { icon: FileText, title: "Reports", body: "Profit and loss and trade reports to download." },
    ],
  },
];

function Platform() {
  return (
    <>
      <PageHero
        title="Everything you need to trade, on web and mobile."
        lead="Watchlists, charts, option chain, orders and reports in one place. Your account looks the same on every device."
      />
      {GROUPS.map((g, gi) => (
        <Section key={g.title} panel={gi === 1}>
          <div className="grid gap-10 lg:grid-cols-[1fr_2fr]">
            <H2>{g.title}.</H2>
            <div className="grid gap-10 sm:grid-cols-3">
              {g.items.map((f) => (
                <div key={f.title}>
                  <span className="grid size-11 place-items-center rounded-xl bg-[rgb(245_165_36/0.15)] text-[var(--bs-marigold)]">
                    <f.icon className="size-5" aria-hidden />
                  </span>
                  <h3 className="mt-4 text-lg font-semibold text-white">{f.title}</h3>
                  <p className="mt-1.5 leading-relaxed text-[var(--bs-muted)]">{f.body}</p>
                </div>
              ))}
            </div>
          </div>
        </Section>
      ))}
      <Section>
        <div className="grid gap-10 md:grid-cols-2">
          <div className="rounded-2xl border border-white/10 p-8">
            <Monitor className="size-7 text-[var(--bs-marigold)]" aria-hidden />
            <h3 className="mt-5 text-2xl font-semibold text-white">Web terminal</h3>
            <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">Trade from any browser. Nothing to install.</p>
            <Link href="/login" className={`mt-6 inline-block font-semibold text-[var(--bs-marigold)] hover:underline ${focus}`}>
              Log in to the terminal
            </Link>
          </div>
          <div className="rounded-2xl border border-white/10 p-8">
            <Smartphone className="size-7 text-[var(--bs-marigold)]" aria-hidden />
            <h3 className="mt-5 text-2xl font-semibold text-white">Mobile app</h3>
            <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">The same account in your pocket, with alerts on the go.</p>
            <Link href="/download" className={`mt-6 inline-block font-semibold text-[var(--bs-marigold)] hover:underline ${focus}`}>
              Download the app
            </Link>
          </div>
        </div>
      </Section>
    </>
  );
}

/* ── About ───────────────────────────────────────────────────────────── */

function About() {
  const { brand } = useSite();
  const values = [
    { icon: Zap, title: "Speed", body: "Orders fill at live exchange prices, with no waiting in a queue." },
    { icon: ShieldCheck, title: "Clarity", body: "Every rupee in and out shows up in your ledger and reports." },
    { icon: Layers, title: "Practice first", body: "A free demo account with virtual money, so you can learn before you risk any." },
  ];
  return (
    <>
      <PageHero
        title={`About ${brand}.`}
        lead={`${brand} is an online trading platform for Indian markets. Stocks, futures & options and commodities on one account, on web and mobile.`}
      />
      <Section>
        <H2>What we focus on.</H2>
        <div className="mt-12 grid gap-12 md:grid-cols-3">
          {values.map((v) => (
            <div key={v.title} className="border-t-2 border-[var(--bs-marigold)] pt-6">
              <v.icon className="size-6 text-[var(--bs-marigold)]" aria-hidden />
              <h3 className="mt-4 text-2xl font-semibold text-white">{v.title}</h3>
              <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">{v.body}</p>
            </div>
          ))}
        </div>
      </Section>
      <Section panel>
        <Stats />
      </Section>
      <Section>
        <div className="grid gap-8 lg:grid-cols-[1fr_1.6fr]">
          <H2>Trade with care.</H2>
          <p className="max-w-[65ch] text-lg leading-relaxed text-[var(--bs-muted)]">
            Prices of stocks, derivatives and commodities move quickly, and leveraged positions can lose more than you expect.
            Start with the demo, use stop-loss orders, and trade only with money you can afford to lose.
          </p>
        </div>
      </Section>
    </>
  );
}

/* ── Contact ─────────────────────────────────────────────────────────── */

function Contact() {
  return (
    <>
      <PageHero title="We're here to help." lead="Clients reach our team through Support inside their account. New here? Start with the demo or register." />
      <Section>
        <div className="grid gap-6 md:grid-cols-3">
          <div className="rounded-2xl border border-white/10 p-8">
            <Headset className="size-7 text-[var(--bs-marigold)]" aria-hidden />
            <h2 className="mt-5 text-2xl font-semibold text-white">Already a client?</h2>
            <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">
              Log in and open Support from the menu to raise a ticket. Our team replies to you there.
            </p>
            <Link
              href="/login"
              className={`mt-6 inline-block rounded-xl bg-[var(--bs-cream)] px-6 py-3 font-semibold text-[var(--bs-ink)] hover:bg-white ${focus}`}
            >
              Log in
            </Link>
          </div>
          <div className="rounded-2xl border border-white/10 p-8">
            <Wallet className="size-7 text-[var(--bs-marigold)]" aria-hidden />
            <h2 className="mt-5 text-2xl font-semibold text-white">New to trading here?</h2>
            <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">Open a real account in a couple of minutes, or try the demo first.</p>
            <div className="mt-6 flex flex-wrap gap-3">
              <Link
                href="/register"
                className={`rounded-xl border border-white/25 px-6 py-3 font-semibold hover:bg-white/10 ${focus}`}
              >
                Register
              </Link>
              <TradeNowButton className="px-6 py-3" />
            </div>
          </div>
          <div className="rounded-2xl border border-white/10 p-8">
            <Smartphone className="size-7 text-[var(--bs-marigold)]" aria-hidden />
            <h2 className="mt-5 text-2xl font-semibold text-white">On your phone</h2>
            <p className="mt-2 leading-relaxed text-[var(--bs-muted)]">Install the app and reach Support from the Profile screen.</p>
            <Link href="/download" className={`mt-6 inline-block font-semibold text-[var(--bs-marigold)] hover:underline ${focus}`}>
              Download the app
            </Link>
          </div>
        </div>
      </Section>
      <Section panel>
        <div className="grid gap-12 lg:grid-cols-[1fr_1.6fr]">
          <H2>Common questions.</H2>
          <Faq />
        </div>
      </Section>
    </>
  );
}

const PAGES: Record<OwnSitePage, () => JSX.Element> = { markets: Markets, platform: Platform, about: About, contact: Contact };

export default function BrandPage({
  page,
  brand,
  logoUrl,
  className = "",
}: {
  page: OwnSitePage;
  brand: string;
  logoUrl: string | null;
  className?: string;
}) {
  const Body = PAGES[page];
  return (
    <Shell brand={brand} logoUrl={logoUrl} className={className}>
      <SiteHeader current={`/${page}`} />
      <main>
        <Body />
        <CtaBand />
      </main>
      <SiteFooter />
    </Shell>
  );
}
