"use client";

// One-screen site for an admin's custom domain (OWN_SITE_HOSTS in
// app/(landing)/page.tsx) instead of the platform landing page: animated
// streak-chart background, "Trade now" = instant demo login, Log in /
// Register in the header, live index strip from the public /ws/marketdata.

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { MotionConfig, motion } from "framer-motion";
import { toast } from "sonner";
import { AuthAPI } from "@/lib/api";
import { STORAGE_KEYS, WS_URL } from "@/lib/constants";
import { useAuthStore } from "@/stores/authStore";
import "./brand-site.css";

const INDICES = [
  { token: "256265", name: "NIFTY 50" },
  { token: "265", name: "SENSEX" },
  { token: "260105", name: "NIFTY BANK" },
];

const EASE = [0.2, 0.8, 0.2, 1] as const;
const money = (n: number) => n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

type Quote = { ltp: number; base: number | null };

function useLiveQuotes() {
  const [quotes, setQuotes] = useState<Record<string, Quote>>({});
  useEffect(() => {
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const open = () => {
      ws = new WebSocket(`${WS_URL}/ws/marketdata`);
      ws.onopen = () => ws?.send(JSON.stringify({ type: "subscribe", tokens: INDICES.map((i) => i.token) }));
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
            next[tok] = { ltp, base: Number(t.prev_close ?? t.close) || prev[tok]?.base || null };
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
  }, []);
  return quotes;
}

function useTradeNow() {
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

/** Each digit is a 0-9 reel; changing `value` rolls the reels. */
function Odometer({ value }: { value: string }) {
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

const focus = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--bs-marigold)]";

function Brand({ brand, logoUrl }: { brand: string; logoUrl: string | null }) {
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

function IndexStrip() {
  const quotes = useLiveQuotes();
  return (
    <div className="flex gap-6 sm:gap-8">
      {INDICES.map((i) => {
        const q = quotes[i.token];
        const pct = q?.base ? ((q.ltp - q.base) / q.base) * 100 : null;
        return (
          <div key={i.token} className="min-w-0">
            <div className="text-[11px] font-semibold text-[var(--bs-muted)]">{i.name}</div>
            <div className="bs-cond mt-1 text-xl font-semibold text-[var(--bs-cream)] sm:text-2xl">
              {q ? (
                <>
                  <span className="sr-only">{money(q.ltp)}</span>
                  <Odometer value={money(q.ltp)} />
                </>
              ) : (
                "—"
              )}
            </div>
            {pct !== null && (
              <div className={`text-xs font-semibold tabular-nums ${pct >= 0 ? "text-[#10b981]" : "text-[#ef4444]"}`}>
                {pct >= 0 ? "▲" : "▼"} {Math.abs(pct).toFixed(2)}%
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export default function BrandSite({
  brand,
  logoUrl,
  className = "",
}: {
  brand: string;
  logoUrl: string | null;
  className?: string;
}) {
  // Nothing platform-branded here to rewrite, so don't keep the page hidden
  // (app/layout.tsx wl-pending) while the entrance animation runs.
  useEffect(() => document.documentElement.classList.remove("wl-pending"), []);
  const { go, busy } = useTradeNow();

  return (
    <MotionConfig reducedMotion="user">
      <div
        className={`bs-root relative flex min-h-[100svh] flex-col overflow-hidden bg-[var(--bs-ink)] text-[var(--bs-cream)] ${className}`}
      >
        <motion.div className="absolute inset-0" initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 1.6 }}>
          <StreakField />
        </motion.div>
        {/* Keeps the headline readable over the streaks. */}
        <div className="bs-veil pointer-events-none absolute inset-0" />

        <header className="relative z-10 mx-auto flex h-20 w-full max-w-7xl items-center justify-between px-5 sm:px-8">
          <Brand brand={brand} logoUrl={logoUrl} />
          <nav className="flex items-center gap-2">
            <Link href="/login" className={`rounded-lg px-4 py-2 text-sm font-semibold text-[var(--bs-cream)] hover:bg-white/10 ${focus}`}>
              Log in
            </Link>
            <Link
              href="/register"
              className={`rounded-lg bg-[var(--bs-cream)] px-4 py-2 text-sm font-semibold text-[var(--bs-ink)] hover:bg-white ${focus}`}
            >
              Register
            </Link>
          </nav>
        </header>

        <motion.main
          className="relative z-10 flex flex-1 flex-col items-center justify-center px-5 text-center"
          initial="hidden"
          animate="show"
          variants={{ show: { transition: { staggerChildren: 0.12, delayChildren: 0.2 } } }}
        >
          <h1 className="text-[clamp(3rem,9vw,7rem)] font-medium text-[var(--bs-cream)] leading-[0.95] tracking-[-0.04em]">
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
            <button
              type="button"
              onClick={go}
              disabled={busy}
              className={`rounded-xl bg-[var(--bs-marigold)] px-10 py-4 text-lg font-bold text-[var(--bs-ink)] shadow-[0_12px_40px_-10px_rgba(245,165,36,0.6)] transition hover:brightness-110 active:scale-[0.98] disabled:opacity-70 ${focus}`}
            >
              {busy ? "Opening demo…" : "Trade now"}
            </button>
            <p className="text-sm text-[var(--bs-muted)]">Opens a demo with ₹50,00,000 virtual money. No KYC, no deposit.</p>
          </motion.div>
        </motion.main>

        <motion.footer
          className="relative z-10 mx-auto flex w-full max-w-7xl flex-col gap-6 px-5 pb-7 sm:px-8 md:flex-row md:items-end md:justify-between"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.8, delay: 0.9 }}
        >
          <p className="max-w-[44ch] text-sm leading-relaxed text-[var(--bs-muted)]">
            Live NSE, BSE and MCX prices. Stocks, F&amp;O and commodities on one account. Trading carries a risk of loss.
          </p>
          <IndexStrip />
        </motion.footer>
      </div>
    </MotionConfig>
  );
}
