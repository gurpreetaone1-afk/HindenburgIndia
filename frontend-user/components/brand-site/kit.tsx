"use client";

// Shared pieces of the own-site website (lib/own-site.ts): page shell,
// header / footer, live quotes, odometer digits, counters, FAQ, CTA band.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { MotionConfig, animate, useInView, useReducedMotion } from "framer-motion";
import { Menu, X } from "lucide-react";
import { toast } from "sonner";
import { AuthAPI } from "@/lib/api";
import { STORAGE_KEYS, WS_URL } from "@/lib/constants";
import { useAuthStore } from "@/stores/authStore";
import "./brand-site.css";

export const EASE = [0.2, 0.8, 0.2, 1] as const;
export const focus =
  "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--bs-marigold)]";
export const money = (n: number) => n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const INDICES = [
  { token: "256265", name: "NIFTY 50", ex: "NSE index" },
  { token: "265", name: "SENSEX", ex: "BSE index" },
  { token: "260105", name: "NIFTY BANK", ex: "NSE index" },
];
export const BOARD = [
  ...INDICES,
  { token: "738561", name: "RELIANCE", ex: "NSE" },
  { token: "341249", name: "HDFC BANK", ex: "NSE" },
  { token: "2953217", name: "TCS", ex: "NSE" },
];

export type Quote = { ltp: number; base: number | null; dir: 1 | -1 | 0; moves: number };

/** Live quotes from the public /ws/marketdata socket (no login needed). */
export function useLiveQuotes(tokens: string[]) {
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  const key = tokens.join(",");
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const open = () => {
      ws = new WebSocket(`${WS_URL}/ws/marketdata`);
      ws.onopen = () => ws?.send(JSON.stringify({ type: "subscribe", tokens: key.split(",") }));
      ws.onmessage = (e) => {
        let m: any;
        try {
          m = JSON.parse(e.data);
        } catch {
          return;
        }
        if (m?.type !== "tick" && m?.type !== "snapshot") return;
        const list: any[] = Array.isArray(m.payload) ? m.payload : [m.payload];
        setQuotes((prev) => {
          const next = { ...prev };
          for (const t of list) {
            const tok = String(t?.token ?? "");
            const ltp = Number(t?.ltp);
            if (!tok || !Number.isFinite(ltp) || ltp <= 0) continue;
            const old = prev[tok];
            const moved = !!old && ltp !== old.ltp;
            next[tok] = {
              ltp,
              base: Number(t.prev_close ?? t.close) || old?.base || null,
              dir: moved ? (ltp > old.ltp ? 1 : -1) : (old?.dir ?? 0),
              moves: (old?.moves ?? 0) + (moved ? 1 : 0),
            };
          }
          return next;
        });
      };
      ws.onclose = () => {
        if (!stopped) retry = setTimeout(open, 5000);
      };
    };
    open();
    return () => {
      stopped = true;
      clearTimeout(retry);
      ws?.close();
    };
  }, [key]);
  return quotes;
}

export const pctOf = (q?: Quote) => (q?.base ? ((q.ltp - q.base) / q.base) * 100 : null);

/** "Trade now": demo login, or the dashboard when already signed in. */
export function useTradeNow() {
  const router = useRouter();
  const user = useAuthStore((s) => s.user);
  const setSession = useAuthStore((s) => s.setSession);
  const [busy, setBusy] = useState(false);
  async function go() {
    if (user && window.localStorage.getItem(STORAGE_KEYS.refreshToken)) return router.push("/dashboard");
    setBusy(true);
    try {
      const pair = await AuthAPI.demoLogin();
      setSession(pair as any);
      toast.success("Demo ready with ₹50,00,000 virtual money");
      router.push("/dashboard");
    } catch {
      toast.error("Couldn't open the demo. Try again in a moment.");
      setBusy(false);
    }
  }
  return { go, busy };
}

export function TradeNowButton({ className = "" }: { className?: string }) {
  const { go, busy } = useTradeNow();
  return (
    <button
      type="button"
      onClick={go}
      disabled={busy}
      className={`rounded-xl bg-[var(--bs-marigold)] font-bold text-[var(--bs-ink)] shadow-[0_12px_40px_-10px_rgba(245,165,36,0.6)] transition hover:brightness-110 active:scale-[0.98] disabled:opacity-70 ${focus} ${className}`}
    >
      {busy ? "Opening demo…" : "Trade now"}
    </button>
  );
}

/** Each digit is a 0-9 reel; changing `value` rolls the reels. */
export function Odometer({ value }: { value: string }) {
  const chars = value.split("");
  return (
    <span className="bs-odo" aria-hidden>
      {chars.map((c, i) => {
        const key = chars.length - i; // keyed from the right so a digit keeps its reel
        return /\d/.test(c) ? (
          <span key={key} className="bs-odo-slot">
            <span className="bs-odo-reel" style={{ transform: `translateY(-${Number(c) * 10}%)` }}>
              {"0123456789".split("").map((d) => (
                <span key={d}>{d}</span>
              ))}
            </span>
          </span>
        ) : (
          <span key={key}>{c}</span>
        );
      })}
    </span>
  );
}

/** Live price as rolling digits (screen readers get the plain number). */
export function LivePrice({ q }: { q?: Quote }) {
  if (!q) return <span className="text-[var(--bs-muted)]">—</span>;
  return (
    <>
      <span className="sr-only">{money(q.ltp)}</span>
      <Odometer value={money(q.ltp)} />
    </>
  );
}

export function Change({ q, className = "" }: { q?: Quote; className?: string }) {
  const pct = pctOf(q);
  if (pct === null) return null;
  return (
    <span className={`font-semibold tabular-nums ${pct >= 0 ? "text-[#10b981]" : "text-[#ef4444]"} ${className}`}>
      {pct >= 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(2)}%
    </span>
  );
}

/** Market-watch panel: six instruments, rows flash when the price moves. */
export function LiveBoard({ quotes }: { quotes: Record<string, Quote> }) {
  const moving = Object.values(quotes).some((q) => q.moves > 0);
  return (
    <div className="overflow-hidden rounded-2xl border border-white/10 bg-[var(--bs-panel)] shadow-[0_30px_80px_-30px_rgba(0,0,0,0.6)]">
      <div className="flex items-center justify-between px-5 py-3.5">
        <span className="text-sm font-semibold">Market watch</span>
        <span className="flex items-center gap-2 text-xs text-[var(--bs-muted)]">
          <span className={`size-2 rounded-full ${moving ? "bs-pulse bg-[#10b981]" : "bg-[var(--bs-muted)]"}`} />
          {moving ? "Live prices" : "Last traded prices"}
        </span>
      </div>
      {BOARD.map((b) => {
        const q = quotes[b.token];
        return (
          <div
            key={b.token}
            className="relative grid grid-cols-[1fr_auto_5.5rem] items-center gap-x-4 overflow-hidden border-t border-white/10 px-5 py-3.5"
          >
            {q && q.moves > 0 && (
              <span key={q.moves} className={`bs-flash ${q.dir > 0 ? "bs-flash-up" : "bs-flash-down"}`} />
            )}
            <div className="min-w-0">
              <div className="truncate text-[15px] font-semibold">{b.name}</div>
              <div className="text-xs text-[var(--bs-muted)]">{b.ex}</div>
            </div>
            <div className="bs-cond text-right text-[24px] font-semibold text-white sm:text-[28px]">
              <LivePrice q={q} />
            </div>
            <Change q={q} className="text-right text-sm" />
          </div>
        );
      })}
    </div>
  );
}

/** Counts up from 0 the first time it scrolls into view. The server HTML
 *  holds the final number, so crawlers and no-JS readers see the real value. */
export function Counter({ to, prefix = "" }: { to: number; prefix?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const inView = useInView(ref, { once: true, margin: "-60px" });
  const reduce = useReducedMotion();
  useEffect(() => {
    const el = ref.current;
    if (!inView || reduce || !el) return;
    const c = animate(0, to, {
      duration: 1.8,
      ease: EASE,
      onUpdate: (v) => {
        el.textContent = prefix + Math.round(v).toLocaleString("en-IN");
      },
    });
    return () => c.stop();
  }, [inView, reduce, to, prefix]);
  return (
    <span ref={ref} className="tabular-nums">
      {prefix + to.toLocaleString("en-IN")}
    </span>
  );
}

export const STATS = [
  { to: 5000000, prefix: "₹", label: "Virtual money in every demo account" },
  { to: 3, label: "Exchanges: NSE, BSE and MCX" },
  { to: 4, label: "Order types: market, limit, SL and SL-M" },
];

export function Stats() {
  return (
    <div className="grid gap-10 sm:grid-cols-3">
      {STATS.map((s) => (
        <div key={s.label}>
          <div className="bs-cond text-[clamp(2.6rem,5vw,3.6rem)] font-extrabold leading-none text-white">
            <Counter to={s.to} prefix={s.prefix} />
          </div>
          <p className="mt-2 text-[15px] text-[var(--bs-muted)]">{s.label}</p>
        </div>
      ))}
    </div>
  );
}

const SiteCtx = createContext<{ brand: string; logoUrl: string | null }>({ brand: "", logoUrl: null });
export const useSite = () => useContext(SiteCtx);

export function Shell({
  brand,
  logoUrl,
  className = "",
  children,
}: {
  brand: string;
  logoUrl: string | null;
  className?: string;
  children: ReactNode;
}) {
  // Nothing platform-branded here to rewrite, so don't keep the page hidden
  // (app/layout.tsx wl-pending) while the entrance animation runs.
  useEffect(() => document.documentElement.classList.remove("wl-pending"), []);
  return (
    <SiteCtx.Provider value={{ brand, logoUrl }}>
      <MotionConfig reducedMotion="user">
        <div className={`bs-root min-h-screen bg-[var(--bs-ink)] text-[var(--bs-cream)] ${className}`}>{children}</div>
      </MotionConfig>
    </SiteCtx.Provider>
  );
}

export function Brand() {
  const { brand, logoUrl } = useSite();
  return (
    <Link href="/" className={`flex items-center gap-2.5 rounded-md ${focus}`}>
      {logoUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={logoUrl} alt="" className="h-8 w-auto" />
      ) : (
        <span className="bs-cond grid size-8 place-items-center rounded-lg bg-[var(--bs-marigold)] text-lg font-extrabold text-[var(--bs-ink)]">
          {brand.charAt(0).toUpperCase()}
        </span>
      )}
      <span className="text-xl font-semibold tracking-tight text-[var(--bs-cream)]">{brand}</span>
    </Link>
  );
}

const NAV = [
  { href: "/markets", label: "Markets" },
  { href: "/platform", label: "Platform" },
  { href: "/about", label: "About" },
  { href: "/contact", label: "Contact" },
];

/** `current` = this page's href (the URL is rewritten, so usePathname can't be trusted). */
export function SiteHeader({ current, overlay = false }: { current?: string; overlay?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <header className={`relative z-20 ${overlay ? "" : "border-b border-white/10"}`}>
      <div className="mx-auto flex h-20 w-full max-w-7xl items-center justify-between gap-3 px-5 sm:px-8">
        <Brand />
        <nav aria-label="Main" className="hidden items-center gap-1 lg:flex">
          {NAV.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              aria-current={current === n.href ? "page" : undefined}
              className={`rounded-lg px-3.5 py-2 text-[15px] font-medium ${
                current === n.href ? "text-white" : "text-[var(--bs-muted)] hover:text-white"
              } ${focus}`}
            >
              {n.label}
            </Link>
          ))}
        </nav>
        <div className="flex items-center gap-1.5 sm:gap-2">
          <Link href="/login" className={`rounded-lg px-3 py-2 text-sm font-semibold hover:bg-white/10 sm:px-4 ${focus}`}>
            Log in
          </Link>
          <Link
            href="/register"
            className={`rounded-lg bg-[var(--bs-cream)] px-3 py-2 text-sm font-semibold text-[var(--bs-ink)] hover:bg-white sm:px-4 ${focus}`}
          >
            Register
          </Link>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            aria-controls="bs-menu"
            aria-label={open ? "Close menu" : "Open menu"}
            className={`grid size-10 place-items-center rounded-lg hover:bg-white/10 lg:hidden ${focus}`}
          >
            {open ? <X className="size-5" /> : <Menu className="size-5" />}
          </button>
        </div>
      </div>
      {open && (
        <nav
          id="bs-menu"
          aria-label="Main"
          className="absolute inset-x-0 top-full border-y border-white/10 bg-[var(--bs-ink)] px-5 py-3 lg:hidden"
        >
          {NAV.map((n) => (
            <Link
              key={n.href}
              href={n.href}
              onClick={() => setOpen(false)}
              aria-current={current === n.href ? "page" : undefined}
              className={`block rounded-lg px-2 py-3 text-lg font-medium ${current === n.href ? "text-white" : "text-[var(--bs-muted)]"} ${focus}`}
            >
              {n.label}
            </Link>
          ))}
        </nav>
      )}
    </header>
  );
}

export function CtaBand() {
  return (
    <section className="border-t border-white/10">
      <div className="mx-auto flex max-w-7xl flex-col items-start gap-6 px-5 py-20 sm:px-8 md:flex-row md:items-center md:justify-between">
        <div>
          <h2 className="text-[clamp(2rem,4.5vw,3.2rem)] font-medium leading-tight tracking-[-0.03em] text-white">
            Practise first with virtual money.
          </h2>
          <p className="mt-2 text-[var(--bs-muted)]">Same live prices, same order types. Switch to a real account when you are ready.</p>
        </div>
        <div className="flex flex-wrap gap-3">
          <TradeNowButton className="px-7 py-3.5 text-base" />
          <Link
            href="/register"
            className={`rounded-xl border border-white/25 px-7 py-3.5 text-base font-semibold hover:bg-white/10 ${focus}`}
          >
            Register
          </Link>
        </div>
      </div>
    </section>
  );
}

export function SiteFooter() {
  const { brand } = useSite();
  const cols = [
    { title: "Product", links: [["/markets", "Markets"], ["/platform", "Platform"], ["/download", "Download app"]] },
    { title: "Company", links: [["/about", "About"], ["/contact", "Contact"]] },
    { title: "Account", links: [["/login", "Log in"], ["/register", "Register"]] },
  ];
  return (
    <footer className="border-t border-white/10 text-[var(--bs-muted)]">
      <div className="mx-auto grid max-w-7xl gap-10 px-5 py-14 sm:px-8 md:grid-cols-[1.4fr_repeat(3,1fr)]">
        <div>
          <Brand />
          <p className="mt-4 max-w-[34ch] text-sm leading-relaxed">Online trading for NSE, BSE and MCX on web and mobile.</p>
        </div>
        {cols.map((c) => (
          <div key={c.title}>
            <h3 className="text-sm font-semibold text-[var(--bs-cream)]">{c.title}</h3>
            <ul className="mt-3 space-y-2 text-sm">
              {c.links.map(([href, label]) => (
                <li key={href}>
                  <Link href={href} className={`rounded hover:text-white ${focus}`}>
                    {label}
                  </Link>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
      <div className="mx-auto max-w-7xl border-t border-white/10 px-5 py-6 text-xs leading-relaxed sm:px-8">
        <p className="max-w-[90ch]">
          Trading in stocks, derivatives and commodities carries a risk of loss. Past performance does not guarantee future
          results. Trade only with money you can afford to lose.
        </p>
        <p className="mt-2">
          © {new Date().getFullYear()} {brand}
        </p>
      </div>
    </footer>
  );
}

export function useFaq() {
  const { brand } = useSite();
  return [
    {
      q: "What is the demo account?",
      a: `Trade now opens a demo account with ₹50,00,000 in virtual money. It uses live prices and the same order types as a real ${brand} account. No KYC or deposit is needed.`,
    },
    {
      q: "How do I open a real account?",
      a: "Click Register, fill in your details and set a password. After you log in, add money from the Wallet to start trading.",
    },
    {
      q: "Which markets can I trade?",
      a: "Stocks on NSE and BSE, index and stock futures & options, and MCX commodities such as gold, silver, crude oil and natural gas.",
    },
    {
      q: "What are the trading hours?",
      a: "NSE and BSE: 9:15 am to 3:30 pm, Monday to Friday. MCX: 9:00 am to 11:30 pm or 11:55 pm depending on the season. Markets are closed on exchange holidays.",
    },
    {
      q: "Is there a mobile app?",
      a: "Yes. Open the Download app page from the footer to install it on your phone. Your account, watchlist and positions are the same on web and mobile.",
    },
    {
      q: "How do I add or withdraw money?",
      a: "Log in and open Wallet. Deposits and withdrawals are listed there with their status, and every entry shows up in your ledger.",
    },
    {
      q: "How do I contact support?",
      a: "Log in and open Support from the menu to raise a ticket. Our team replies to you there.",
    },
  ];
}

export function Faq() {
  const items = useFaq();
  return (
    <div className="divide-y divide-white/10 border-y border-white/10">
      {items.map((f) => (
        <details key={f.q} className="group">
          <summary
            className={`flex cursor-pointer list-none items-center justify-between gap-6 py-5 text-lg font-medium text-white [&::-webkit-details-marker]:hidden ${focus}`}
          >
            {f.q}
            <span
              aria-hidden
              className="grid size-8 shrink-0 place-items-center rounded-full border border-white/20 text-xl leading-none transition group-open:rotate-45"
            >
              +
            </span>
          </summary>
          <p className="max-w-[70ch] pb-6 leading-relaxed text-[var(--bs-muted)]">{f.a}</p>
        </details>
      ))}
    </div>
  );
}
