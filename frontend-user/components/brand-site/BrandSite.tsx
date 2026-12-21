"use client";

// Home page of the own-site website (lib/own-site.ts): full-screen hero with
// the streak-chart animation, then live board, markets, platform, steps,
// numbers, FAQ. Shared pieces live in ./kit.

import Link from "next/link";
import { useEffect, useRef, type ReactNode } from "react";
import { motion } from "framer-motion";
import { BellRing, BookOpenText, ChartLine, Layers, SlidersHorizontal, Zap } from "lucide-react";
import {
  BOARD,
  Change,
  CtaBand,
  EASE,
  Faq,
  INDICES,
  LiveBoard,
  LivePrice,
  Shell,
  SiteFooter,
  SiteHeader,
  Stats,
  TradeNowButton,
  focus,
  useLiveQuotes,
  type Quote,
} from "./kit";

const STREAK_COLORS = ["#f5a524", "#f3ead2", "#e2c35c", "#86a9b9", "#4a6797", "#c98a1c"];

/** Background: bundles of light streaks whose lengths ride a slow wave, so
 *  the field reads as a market chart rising to the right. One static frame
 *  when the visitor prefers reduced motion. */
function StreakField() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const COLS = window.innerWidth < 768 ? 120 : 230;
    const PER = 4;
    const streaks = Array.from({ length: COLS * PER }, (_, i) => ({
      u: (Math.floor(i / PER) + Math.random()) / COLS,
      len: 0.55 + Math.random() * 0.45,
      w: 1.5 + Math.random() * 3.5,
      color: STREAK_COLORS[Math.floor(Math.random() * STREAK_COLORS.length)],
      alpha: 0.3 + Math.random() * 0.6,
      phase: Math.random() * Math.PI * 2,
    }));
    const ang = (56 * Math.PI) / 180;
    const dx = Math.cos(ang);
    const dy = -Math.sin(ang);
    let w = 0;
    let h = 0;
    let raf = 0;

    const draw = (ms: number) => {
      const t = ms / 1000;
      ctx.clearRect(0, 0, w, h);
      for (const s of streaks) {
        // Every streak starts below the bottom edge; lengths grow to the
        // right (the trend) and ride a slow wave, so the top edge of the
        // field is a rising chart line.
        const bx = -0.7 * w + s.u * 1.75 * w;
        const by = h * 1.04;
        const wave =
          0.22 * Math.sin(s.u * 7 + t * 0.45) +
          0.12 * Math.sin(s.u * 19 - t * 0.7) +
          0.05 * Math.sin(t * 1.4 + s.phase);
        const L = h * Math.max(0.05, (0.2 + 0.75 * s.u + wave) * s.len) * 1.25;
        const ex = bx + dx * L;
        const ey = by + dy * L;
        ctx.globalAlpha = s.alpha;
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.w;
        ctx.beginPath();
        ctx.moveTo(bx, by);
        ctx.lineTo(ex, ey);
        ctx.stroke();
        // Lit tip, like the end face of a bar.
        ctx.globalAlpha = Math.min(1, s.alpha + 0.35);
        ctx.strokeStyle = "#fff4dc";
        ctx.beginPath();
        ctx.moveTo(ex - dx * 7, ey - dy * 7);
        ctx.lineTo(ex, ey);
        ctx.stroke();
      }
      ctx.globalAlpha = 1;
      if (!reduce) raf = requestAnimationFrame(draw);
    };
    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = canvas.clientWidth;
      h = canvas.clientHeight;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (reduce) draw(0);
    };
    resize();
    window.addEventListener("resize", resize);
    if (!reduce) raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", resize);
    };
  }, []);
  return <canvas ref={ref} aria-hidden className="absolute inset-0 h-full w-full" />;
}

function IndexStrip({ quotes }: { quotes: Record<string, Quote> }) {
  return (
    <div className="flex gap-6 sm:gap-8">
      {INDICES.map((i) => (
        <div key={i.token} className="min-w-0">
          <div className="text-[11px] font-semibold text-[var(--bs-muted)]">{i.name}</div>
          <div className="bs-cond mt-1 text-xl font-semibold sm:text-2xl">
            <LivePrice q={quotes[i.token]} />
          </div>
          <Change q={quotes[i.token]} className="text-xs" />
        </div>
      ))}
    </div>
  );
}

function Hero({ quotes }: { quotes: Record<string, Quote> }) {
  return (
    <section className="relative flex min-h-[100svh] flex-col overflow-hidden">
      <motion.div className="absolute inset-0" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 1.6 }}>
        <StreakField />
      </motion.div>
      {/* Keeps the headline readable over the streaks. */}
      <div className="bs-veil pointer-events-none absolute inset-0" />

      <SiteHeader overlay />

      <motion.div
        className="relative z-10 flex flex-1 flex-col items-center justify-center px-5 text-center"
        initial="hidden"
        animate="show"
        variants={{ show: { transition: { staggerChildren: 0.12, delayChildren: 0.2 } } }}
      >
        <h1 className="text-[clamp(3rem,9vw,7rem)] font-medium leading-[0.95] tracking-[-0.04em] text-[var(--bs-cream)]">
          {["Trade every", "Indian market."].map((line) => (
            <motion.span
              key={line}
              className="block"
              variants={{ hidden: { opacity: 0, y: 30 }, show: { opacity: 1, y: 0, transition: { duration: 0.8, ease: EASE } } }}
            >
              {line}
            </motion.span>
          ))}
        </h1>
        <motion.div
          className="mt-10 flex flex-col items-center gap-3"
          variants={{ hidden: { opacity: 0, y: 16 }, show: { opacity: 1, y: 0, transition: { duration: 0.7, ease: EASE } } }}
        >
          <TradeNowButton className="px-10 py-4 text-lg" />
          <p className="text-sm text-[var(--bs-muted)]">Opens a demo with ₹50,00,000 virtual money. No KYC, no deposit.</p>
        </motion.div>
      </motion.div>

      <motion.div
        className="relative z-10 mx-auto flex w-full max-w-7xl flex-col gap-6 px-5 pb-7 sm:px-8 md:flex-row md:items-end md:justify-between"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.8, delay: 0.9 }}
      >
        <p className="max-w-[44ch] text-sm leading-relaxed text-[var(--bs-muted)]">
          Live NSE, BSE and MCX prices. Stocks, F&amp;O and commodities on one account. Trading carries a risk of loss.
        </p>
        <IndexStrip quotes={quotes} />
      </motion.div>
    </section>
  );
}

function H2({ children }: { children: ReactNode }) {
  return <h2 className="text-[clamp(2rem,4.5vw,3.2rem)] font-medium leading-[1.05] tracking-[-0.03em] text-white">{children}</h2>;
}

function MoreLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className={`mt-6 inline-block rounded-md font-semibold text-[var(--bs-marigold)] underline-offset-4 hover:underline ${focus}`}
    >
      {children}
    </Link>
  );
}

const SEGMENTS = [
  {
    title: "Stocks",
    where: "NSE and BSE",
    body: "Buy and sell shares intraday or carry them forward.",
    eg: "RELIANCE, HDFC BANK, TCS, INFY",
  },
  {
    title: "Futures & options",
    where: "NSE and BSE",
    body: "Index and stock F&O with a live option chain.",
    eg: "NIFTY, BANKNIFTY, SENSEX",
  },
  {
    title: "Commodities",
    where: "MCX",
    body: "Futures and options on metals and energy.",
    eg: "GOLD, SILVER, CRUDEOIL, NATURALGAS",
  },
];

const FEATURES = [
  { icon: Zap, title: "Instant market orders", body: "Market orders fill straight away at the live price." },
  { icon: SlidersHorizontal, title: "Limit, SL and SL-M", body: "Set your price or a trigger and the order waits for it." },
  { icon: Layers, title: "Option chain", body: "Strikes, premiums and expiries on one screen." },
  { icon: ChartLine, title: "Charts", body: "Live candles for every instrument you trade." },
  { icon: BellRing, title: "Price alerts", body: "Get notified when a price crosses your level." },
  { icon: BookOpenText, title: "Ledger and reports", body: "Every trade, charge and payment, ready to download." },
];

const STEPS = [
  { title: "Register", body: "Create your account in a couple of minutes." },
  { title: "Add money", body: "Top up your wallet from the app or the website." },
  { title: "Place your first trade", body: "Pick from your watchlist and buy or sell at live prices." },
];

export default function BrandSite({
  brand,
  logoUrl,
  className = "",
}: {
  brand: string;
  logoUrl: string | null;
  className?: string;
}) {
  const quotes = useLiveQuotes(BOARD.map((b) => b.token));

  return (
    <Shell brand={brand} logoUrl={logoUrl} className={className}>
      <Hero quotes={quotes} />

      <main>
        <section className="border-t border-white/10">
          <div className="mx-auto grid max-w-7xl items-center gap-12 px-5 py-24 sm:px-8 md:grid-cols-[1fr_1.1fr]">
            <div>
              <H2>Live prices, tick by tick.</H2>
              <p className="mt-5 max-w-[46ch] text-lg leading-relaxed text-[var(--bs-muted)]">
                Indices and stocks update as the exchanges trade. The same feed drives your watchlist, charts, positions and
                orders.
              </p>
              <MoreLink href="/markets">See all markets</MoreLink>
            </div>
            <LiveBoard quotes={quotes} />
          </div>
        </section>

        <section className="border-t border-white/10">
          <div className="mx-auto max-w-7xl px-5 py-24 sm:px-8">
            <H2>One account, every market.</H2>
            <div className="mt-12 grid gap-10 md:grid-cols-3">
              {SEGMENTS.map((s) => (
                <div key={s.title} className="border-t-2 border-[var(--bs-marigold)] pt-6">
                  <h3 className="text-2xl font-semibold text-white">{s.title}</h3>
                  <p className="mt-1 text-sm text-[var(--bs-muted)]">{s.where}</p>
                  <p className="mt-4 leading-relaxed">{s.body}</p>
                  <p className="bs-cond mt-4 text-lg font-semibold text-[var(--bs-marigold)]">{s.eg}</p>
                </div>
              ))}
            </div>
            <MoreLink href="/markets">Markets and trading hours</MoreLink>
          </div>
        </section>

        <section className="bg-[var(--bs-panel)]">
          <div className="mx-auto max-w-7xl px-5 py-24 sm:px-8">
            <H2>Everything you need in one terminal.</H2>
            <div className="mt-12 grid gap-x-10 gap-y-12 sm:grid-cols-2 lg:grid-cols-3">
              {FEATURES.map((f) => (
                <div key={f.title} className="flex gap-4">
                  <span className="grid size-11 shrink-0 place-items-center rounded-xl bg-[rgb(245_165_36/0.15)] text-[var(--bs-marigold)]">
                    <f.icon className="size-5" aria-hidden />
                  </span>
                  <div>
                    <h3 className="text-lg font-semibold text-white">{f.title}</h3>
                    <p className="mt-1.5 leading-relaxed text-[var(--bs-muted)]">{f.body}</p>
                  </div>
                </div>
              ))}
            </div>
            <MoreLink href="/platform">Explore the platform</MoreLink>
          </div>
        </section>

        {/* The one light section: the steps are the page's turning point. */}
        <section className="bg-[var(--bs-cream)] text-[var(--bs-ink)]">
          <div className="mx-auto max-w-7xl px-5 py-24 sm:px-8">
            <h2 className="text-[clamp(2rem,4.5vw,3.2rem)] font-medium leading-[1.05] tracking-[-0.03em]">Start in three steps.</h2>
            <ol className="mt-12 grid gap-10 md:grid-cols-3">
              {STEPS.map((s, i) => (
                <li key={s.title}>
                  <span className="bs-cond text-6xl font-extrabold leading-none text-[#b8740c]">{i + 1}</span>
                  <h3 className="mt-4 text-xl font-semibold">{s.title}</h3>
                  <p className="mt-2 leading-relaxed text-[#4b587c]">{s.body}</p>
                </li>
              ))}
            </ol>
            <Link
              href="/register"
              className={`mt-12 inline-block rounded-xl bg-[var(--bs-ink)] px-7 py-3.5 font-semibold text-[var(--bs-cream)] hover:brightness-125 ${focus}`}
            >
              Register now
            </Link>
          </div>
        </section>

        <section>
          <div className="mx-auto max-w-7xl px-5 py-24 sm:px-8">
            <Stats />
          </div>
        </section>

        <section className="border-t border-white/10">
          <div className="mx-auto grid max-w-7xl gap-12 px-5 py-24 sm:px-8 lg:grid-cols-[1fr_1.6fr]">
            <div>
              <H2>Questions, answered.</H2>
              <p className="mt-5 text-[var(--bs-muted)]">Can&apos;t find what you need?</p>
              <MoreLink href="/contact">Contact us</MoreLink>
            </div>
            <Faq />
          </div>
        </section>

        <CtaBand />
      </main>

      <SiteFooter />
    </Shell>
  );
}
