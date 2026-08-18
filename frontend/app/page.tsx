"use client";

import { motion, useScroll, useTransform, AnimatePresence } from "framer-motion";
import type { ReactNode } from "react";
import { useState, useRef, useCallback, useEffect } from "react";
import { Code2, GitPullRequest, Zap, Shield, BarChart3, X, Sun, Moon } from "lucide-react";

const GithubIcon = ({ size = 18 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor">
    <path d="M12 2C6.477 2 2 6.477 2 12c0 4.418 2.865 8.166 6.839 9.489.5.092.682-.217.682-.482 0-.237-.009-.868-.013-1.703-2.782.604-3.369-1.342-3.369-1.342-.454-1.154-1.11-1.462-1.11-1.462-.908-.62.069-.608.069-.608 1.003.07 1.531 1.03 1.531 1.03.892 1.529 2.341 1.087 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.11-4.555-4.943 0-1.091.39-1.984 1.029-2.683-.103-.253-.446-1.27.098-2.647 0 0 .84-.269 2.75 1.025A9.578 9.578 0 0 1 12 6.836a9.59 9.59 0 0 1 2.504.337c1.909-1.294 2.747-1.025 2.747-1.025.546 1.377.203 2.394.1 2.647.64.699 1.028 1.592 1.028 2.683 0 3.842-2.339 4.687-4.566 4.935.359.309.678.919.678 1.852 0 1.336-.012 2.415-.012 2.743 0 .267.18.578.688.48C19.138 20.163 22 16.418 22 12c0-5.523-4.477-10-10-10z" />
  </svg>
);

const LinkedinIcon = ({ size = 18 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor">
    <path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433a2.062 2.062 0 0 1-2.063-2.065 2.064 2.064 0 1 1 2.063 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z" />
  </svg>
);

const spring = { type: "spring" as const, stiffness: 300, damping: 30 };

function DotGrid() {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const mouseRef = useRef({ x: -1000, y: -1000 });
  const rafRef = useRef<number>(0);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const GAP = 24;
    const DOT_RADIUS = 1;
    const INFLUENCE_RADIUS = 120;
    const MAX_DISPLACEMENT = 8;

    function resize() {
      canvas!.width = window.innerWidth;
      canvas!.height = window.innerHeight;
    }
    resize();
    window.addEventListener("resize", resize);

    function handleMouseMove(e: MouseEvent) {
      mouseRef.current = { x: e.clientX, y: e.clientY };
    }
    window.addEventListener("mousemove", handleMouseMove);

    function draw() {
      const w = canvas!.width;
      const h = canvas!.height;
      ctx!.clearRect(0, 0, w, h);

      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      const baseColor = isDark ? "rgba(255,255,255," : "rgba(0,0,0,";
      const baseAlpha = isDark ? 0.1 : 0.12;
      const highlightAlpha = isDark ? 0.5 : 0.4;
      const mx = mouseRef.current.x;
      const my = mouseRef.current.y;

      const startCol = Math.max(0, Math.floor((mx - INFLUENCE_RADIUS) / GAP) - 1);
      const endCol = Math.min(Math.ceil(w / GAP), Math.ceil((mx + INFLUENCE_RADIUS) / GAP) + 1);
      const startRow = Math.max(0, Math.floor((my - INFLUENCE_RADIUS) / GAP) - 1);
      const endRow = Math.min(Math.ceil(h / GAP), Math.ceil((my + INFLUENCE_RADIUS) / GAP) + 1);

      // Draw all non-affected dots in one batch
      ctx!.fillStyle = baseColor + baseAlpha + ")";
      for (let x = GAP; x < w; x += GAP) {
        for (let y = GAP; y < h; y += GAP) {
          const col = x / GAP;
          const row = y / GAP;
          if (col >= startCol && col <= endCol && row >= startRow && row <= endRow) continue;
          ctx!.beginPath();
          ctx!.arc(x, y, DOT_RADIUS, 0, Math.PI * 2);
          ctx!.fill();
        }
      }

      // Draw affected dots with displacement and glow
      for (let col = startCol; col <= endCol; col++) {
        for (let row = startRow; row <= endRow; row++) {
          const bx = col * GAP;
          const by = row * GAP;
          if (bx <= 0 || by <= 0 || bx >= w || by >= h) continue;

          const dx = bx - mx;
          const dy = by - my;
          const dist = Math.sqrt(dx * dx + dy * dy);

          if (dist > INFLUENCE_RADIUS) {
            ctx!.fillStyle = baseColor + baseAlpha + ")";
            ctx!.beginPath();
            ctx!.arc(bx, by, DOT_RADIUS, 0, Math.PI * 2);
            ctx!.fill();
            continue;
          }

          const t = 1 - dist / INFLUENCE_RADIUS;
          const angle = Math.atan2(dy, dx);
          const push = t * t * MAX_DISPLACEMENT;
          const px = bx + Math.cos(angle) * push;
          const py = by + Math.sin(angle) * push;
          const alpha = baseAlpha + (highlightAlpha - baseAlpha) * t;
          const r = DOT_RADIUS + t * 1.2;

          ctx!.fillStyle = baseColor + alpha.toFixed(3) + ")";
          ctx!.beginPath();
          ctx!.arc(px, py, r, 0, Math.PI * 2);
          ctx!.fill();
        }
      }

      rafRef.current = requestAnimationFrame(draw);
    }

    rafRef.current = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(rafRef.current);
      window.removeEventListener("resize", resize);
      window.removeEventListener("mousemove", handleMouseMove);
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="fixed inset-0 z-0 pointer-events-none"
    />
  );
}

function ThemeToggle({ onToggle, isDark }: { onToggle: (e: React.MouseEvent) => void; isDark: boolean }) {
  return (
    <button
      onClick={onToggle}
      className="w-8 h-8 rounded-full flex items-center justify-center cursor-pointer shrink-0"
      style={{
        backgroundColor: isDark ? "rgba(255,255,255,0.1)" : "rgba(0,0,0,0.06)",
        border: `1px solid ${isDark ? "rgba(255,255,255,0.15)" : "rgba(0,0,0,0.1)"}`,
      }}
      aria-label={isDark ? "Switch to light mode" : "Switch to dark mode"}
    >
      <AnimatePresence mode="wait" initial={false}>
        {isDark ? (
          <motion.div
            key="sun"
            initial={{ scale: 0, rotate: -90 }}
            animate={{ scale: 1, rotate: 0 }}
            exit={{ scale: 0, rotate: 90 }}
            transition={{ duration: 0.2 }}
          >
            <Sun size={14} className="text-[var(--foreground)]" />
          </motion.div>
        ) : (
          <motion.div
            key="moon"
            initial={{ scale: 0, rotate: 90 }}
            animate={{ scale: 1, rotate: 0 }}
            exit={{ scale: 0, rotate: -90 }}
            transition={{ duration: 0.2 }}
          >
            <Moon size={14} className="text-[var(--foreground)]" />
          </motion.div>
        )}
      </AnimatePresence>
    </button>
  );
}

function CircularReveal({ isDark, origin }: { isDark: boolean; origin: { x: number; y: number } | null }) {
  const [revealing, setRevealing] = useState(false);
  const [revealTheme, setRevealTheme] = useState<"light" | "dark">("dark");
  const prevDark = useRef(isDark);

  useEffect(() => {
    if (prevDark.current !== isDark && origin) {
      setRevealTheme(isDark ? "dark" : "light");
      setRevealing(true);
      prevDark.current = isDark;
    }
  }, [isDark, origin]);

  if (!revealing || !origin) return null;

  const maxDim = Math.max(window.innerWidth, window.innerHeight);
  const maxRadius = Math.sqrt(maxDim * maxDim + maxDim * maxDim);

  return (
    <motion.div
      className="fixed inset-0 z-[5] pointer-events-none"
      style={{
        backgroundColor: revealTheme === "dark" ? "#000000" : "#FAFAFC",
        clipPath: `circle(0px at ${origin.x}px ${origin.y}px)`,
      }}
      animate={{
        clipPath: `circle(${maxRadius}px at ${origin.x}px ${origin.y}px)`,
      }}
      transition={{ duration: 0.6, ease: [0.4, 0, 0.2, 1] }}
      onAnimationComplete={() => setRevealing(false)}
    />
  );
}

function Blob({ className }: { className: string }) {
  return (
    <motion.div
      className={`absolute rounded-full blur-3xl opacity-30 ${className}`}
      animate={{ scale: [1, 1.08, 1], x: [0, 20, 0], y: [0, -15, 0] }}
      transition={{ duration: 12, repeat: Infinity, ease: "easeInOut" }}
    />
  );
}

function Navbar({ onToggle, isDark }: { onToggle: (e: React.MouseEvent) => void; isDark: boolean }) {
  const { scrollY } = useScroll();
  const scale = useTransform(scrollY, [0, 100], [1, 0.96]);
  const paddingY = useTransform(scrollY, [0, 100], [14, 10]);

  return (
    <motion.nav
      style={{ scale }}
      className="fixed top-6 left-1/2 -translate-x-1/2 z-50 w-auto"
    >
      <motion.div
        style={{
          paddingTop: paddingY,
          paddingBottom: paddingY,
          backdropFilter: "blur(40px) saturate(180%)",
          backgroundColor: "var(--glass-bg)",
          border: "1px solid var(--glass-border)",
          boxShadow: `0 4px 32px var(--glass-shadow)`,
        }}
        className="flex items-center gap-8 px-6 rounded-full"
      >
        <div className="flex items-center gap-2">
          <Code2 size={18} style={{ color: "var(--accent)" }} />
          <span className="font-semibold text-sm tracking-tight" style={{ color: "var(--foreground)" }}>codin-cool</span>
        </div>
        <div className="flex items-center gap-6">
          <a href="#features" className="text-sm transition-colors" style={{ color: "var(--text-secondary)" }}>Features</a>
          <a href="#how" className="text-sm transition-colors" style={{ color: "var(--text-secondary)" }}>How it works</a>
        </div>
        <div className="flex items-center gap-3">
          <ThemeToggle onToggle={onToggle} isDark={isDark} />
          <a
            href="https://github.com/apps/codin-cool"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-2 text-white text-sm font-medium px-4 py-2 rounded-full transition-colors"
            style={{ backgroundColor: "var(--accent)" }}
          >
            <GithubIcon size={14} />
            Install
          </a>
        </div>
      </motion.div>
    </motion.nav>
  );
}

const features = [
  {
    icon: <GitPullRequest size={24} style={{ color: "var(--accent)" }} />,
    title: "Instant PR Reviews",
    body: "Every pull request gets a thorough AI review the moment it opens or updates.",
    wide: true,
  },
  {
    icon: <Zap size={24} style={{ color: "var(--accent)" }} />,
    title: "Zero Wait",
    body: "Async workers process reviews in the background—your team never waits.",
  },
  {
    icon: <Shield size={24} style={{ color: "var(--accent)" }} />,
    title: "Secure by Design",
    body: "Raw diffs never persist. Only identifiers flow through the queue.",
  },
  {
    icon: <BarChart3 size={24} style={{ color: "var(--accent)" }} />,
    title: "Contextual Depth",
    body: "Function-call graphs give the LLM real codebase context, not just a raw diff.",
    wide: true,
  },
];

function FeatureCard({ icon, title, body, wide }: { icon: ReactNode; title: string; body: string; wide?: boolean }) {
  return (
    <motion.div
      whileHover={{ scale: 1.02 }}
      transition={spring}
      className={`rounded-3xl p-8 flex flex-col gap-4 ${wide ? "col-span-2" : "col-span-1"}`}
      style={{
        backdropFilter: "blur(40px) saturate(180%)",
        backgroundColor: "var(--glass-bg)",
        border: "1px solid var(--glass-border)",
        boxShadow: `0 4px 32px var(--glass-shadow)`,
      }}
    >
      <div className="w-12 h-12 rounded-2xl flex items-center justify-center"
        style={{ backgroundColor: "var(--icon-bg)", border: "1px solid var(--icon-border)" }}>
        {icon}
      </div>
      <div>
        <h3 className="font-semibold text-lg tracking-tight" style={{ color: "var(--foreground)" }}>{title}</h3>
        <p className="text-base leading-relaxed mt-1" style={{ color: "var(--text-secondary)" }}>{body}</p>
      </div>
    </motion.div>
  );
}

export default function Home() {
  const [isDark, setIsDark] = useState(false);
  const [clickOrigin, setClickOrigin] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    if (mq.matches) {
      setIsDark(true);
      document.documentElement.setAttribute("data-theme", "dark");
    }
    const handler = (e: MediaQueryListEvent) => {
      setIsDark(e.matches);
      document.documentElement.setAttribute("data-theme", e.matches ? "dark" : "light");
    };
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, []);

  const handleToggle = useCallback((e: React.MouseEvent) => {
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setClickOrigin({ x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 });
    const next = !isDark;
    setIsDark(next);
    document.documentElement.setAttribute("data-theme", next ? "dark" : "light");
  }, [isDark]);

  return (
    <div className="min-h-screen relative overflow-hidden" style={{ backgroundColor: "var(--background)" }}>
      <DotGrid />
      <CircularReveal isDark={isDark} origin={clickOrigin} />

      {/* Background blobs */}
      <Blob className={`w-96 h-96 top-0 -left-20 ${isDark ? "bg-blue-900" : "bg-blue-200"}`} />
      <Blob className={`w-80 h-80 top-40 right-0 ${isDark ? "bg-indigo-900" : "bg-indigo-100"}`} />
      <Blob className={`w-64 h-64 bottom-40 left-1/3 ${isDark ? "bg-sky-900" : "bg-sky-100"}`} />

      <Navbar onToggle={handleToggle} isDark={isDark} />

      {/* Hero */}
      <section className="flex flex-col items-center justify-center text-center pt-52 pb-40 px-6 relative z-10">
        <motion.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
          className="flex flex-col items-center gap-6 max-w-2xl"
        >
          <h1 className="text-[64px] font-bold leading-none tracking-tight" style={{ color: "var(--foreground)" }}>
            Code review,<br />
            <span style={{ color: "var(--accent)" }}>automated.</span>
          </h1>
          <p className="text-2xl font-normal leading-relaxed max-w-lg" style={{ color: "var(--text-secondary)" }}>
            GitHub App that reviews every pull request instantly with AI—no setup, no friction.
          </p>
          <div className="flex items-center gap-4 mt-2">
            <a
              href="https://github.com/apps/codin-cool"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2 text-white font-medium px-7 py-3.5 rounded-full text-base transition-colors"
              style={{ backgroundColor: "var(--accent)" }}
            >
              <GithubIcon size={18} />
              Get Started Free
            </a>
            <a href="#features" className="text-base font-medium transition-colors px-4" style={{ color: "var(--text-secondary)" }}>
              See features →
            </a>
          </div>
        </motion.div>
      </section>

      {/* Feature bento */}
      <section id="features" className="max-w-5xl mx-auto px-6 pb-40 relative z-10">
        <div className="grid grid-cols-3 gap-4">
          {features.map((f) => (
            <FeatureCard key={f.title} {...f} />
          ))}
        </div>
      </section>

      {/* How it works */}
      <section id="how" className="max-w-3xl mx-auto px-6 pb-40 text-center relative z-10">
        <h2 className="text-4xl font-bold tracking-tight mb-4" style={{ color: "var(--foreground)" }}>How it works</h2>
        <p className="text-lg mb-16" style={{ color: "var(--text-secondary)" }}>Three steps from zero to automated reviews.</p>
        <div className="flex flex-col gap-6">
          {[
            { step: "01", title: "Install the GitHub App", body: "One click grants codin-cool access to your chosen repositories." },
            { step: "02", title: "Open a pull request", body: "A webhook fires instantly. A durable worker picks it up within seconds." },
            { step: "03", title: "Read the review", body: "Inline comments appear directly on the PR from the AI reviewer." },
          ].map(({ step, title, body }) => (
            <motion.div
              key={step}
              whileHover={{ scale: 1.01 }}
              transition={spring}
              className="flex items-start gap-6 rounded-3xl p-8 text-left"
              style={{
                backdropFilter: "blur(40px) saturate(180%)",
                backgroundColor: "var(--glass-bg)",
                border: "1px solid var(--glass-border)",
                boxShadow: `0 4px 32px var(--glass-shadow)`,
              }}
            >
              <span className="font-bold text-lg shrink-0 mt-0.5" style={{ color: "var(--accent)" }}>{step}</span>
              <div>
                <h3 className="font-semibold text-lg" style={{ color: "var(--foreground)" }}>{title}</h3>
                <p className="text-base mt-1 leading-relaxed" style={{ color: "var(--text-secondary)" }}>{body}</p>
              </div>
            </motion.div>
          ))}
        </div>
      </section>

      {/* Footer */}
      <footer
        className="w-full px-10 py-7 flex items-center justify-between relative z-10"
        style={{
          backdropFilter: "blur(40px) saturate(180%)",
          backgroundColor: "var(--glass-bg)",
          borderTop: "1px solid var(--glass-border)",
        }}
      >
        <span className="text-sm" style={{ color: "var(--text-secondary)" }}>© 2026 codin-cool</span>
        <div className="flex items-center gap-5">
          <a href="https://github.com/lakshinkhurana/codin-cool" target="_blank" rel="noopener noreferrer"
            className="transition-colors" style={{ color: "var(--text-secondary)" }}>
            <GithubIcon size={18} />
          </a>
          <a href="#" className="transition-colors" style={{ color: "var(--text-secondary)" }}>
            <X size={18} />
          </a>
          <a href="#" className="transition-colors" style={{ color: "var(--text-secondary)" }}>
            <LinkedinIcon size={18} />
          </a>
        </div>
      </footer>
    </div>
  );
}
