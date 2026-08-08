"use client";

import { motion, useScroll, useTransform } from "framer-motion";
import type { ReactNode } from "react";
import { Code2, GitPullRequest, Zap, Shield, BarChart3, X } from "lucide-react";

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

function Blob({ className }: { className: string }) {
  return (
    <motion.div
      className={`absolute rounded-full blur-3xl opacity-30 ${className}`}
      animate={{ scale: [1, 1.08, 1], x: [0, 20, 0], y: [0, -15, 0] }}
      transition={{ duration: 12, repeat: Infinity, ease: "easeInOut" }}
    />
  );
}

function Navbar() {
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
          backgroundColor: "rgba(255,255,255,0.4)",
          border: "1px solid rgba(255,255,255,0.5)",
          boxShadow: "0 4px 32px rgba(0,0,0,0.08)",
        }}
        className="flex items-center gap-8 px-6 rounded-full"
      >
        <div className="flex items-center gap-2">
          <Code2 size={18} className="text-[#0071E3]" />
          <span className="font-semibold text-[#1D1D1F] text-sm tracking-tight">codin-cool</span>
        </div>
        <div className="flex items-center gap-6">
          <a href="#features" className="text-[#86868B] text-sm hover:text-[#1D1D1F] transition-colors">Features</a>
          <a href="#how" className="text-[#86868B] text-sm hover:text-[#1D1D1F] transition-colors">How it works</a>
        </div>
        <a
          href="https://github.com/apps/codin-cool"
          target="_blank"
          rel="noopener noreferrer"
          className="flex items-center gap-2 bg-[#0071E3] text-white text-sm font-medium px-4 py-2 rounded-full hover:bg-[#0077ED] transition-colors"
        >
          <GithubIcon size={14} />
          Install
        </a>
      </motion.div>
    </motion.nav>
  );
}

const features = [
  {
    icon: <GitPullRequest size={24} className="text-[#0071E3]" />,
    title: "Instant PR Reviews",
    body: "Every pull request gets a thorough AI review the moment it opens or updates.",
    wide: true,
  },
  {
    icon: <Zap size={24} className="text-[#0071E3]" />,
    title: "Zero Wait",
    body: "Async workers process reviews in the background—your team never waits.",
  },
  {
    icon: <Shield size={24} className="text-[#0071E3]" />,
    title: "Secure by Design",
    body: "Raw diffs never persist. Only identifiers flow through the queue.",
  },
  {
    icon: <BarChart3 size={24} className="text-[#0071E3]" />,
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
        backgroundColor: "rgba(255,255,255,0.4)",
        border: "1px solid rgba(255,255,255,0.5)",
        boxShadow: "0 4px 32px rgba(0,0,0,0.06)",
      }}
    >
      <div className="w-12 h-12 rounded-2xl flex items-center justify-center"
        style={{ backgroundColor: "rgba(0,113,227,0.08)", border: "1px solid rgba(0,113,227,0.12)" }}>
        {icon}
      </div>
      <div>
        <h3 className="text-[#1D1D1F] font-semibold text-lg tracking-tight">{title}</h3>
        <p className="text-[#86868B] text-base leading-relaxed mt-1">{body}</p>
      </div>
    </motion.div>
  );
}

export default function Home() {
  return (
    <div className="min-h-screen relative overflow-hidden" style={{ backgroundColor: "#FAFAFC" }}>
      {/* Background blobs */}
      <Blob className="w-96 h-96 bg-blue-200 top-0 -left-20" />
      <Blob className="w-80 h-80 bg-indigo-100 top-40 right-0" />
      <Blob className="w-64 h-64 bg-sky-100 bottom-40 left-1/3" />

      <Navbar />

      {/* Hero */}
      <section className="flex flex-col items-center justify-center text-center pt-52 pb-40 px-6">
        <motion.div
          initial={{ opacity: 0, y: 24 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
          className="flex flex-col items-center gap-6 max-w-2xl"
        >
          <h1 className="text-[64px] font-bold leading-none tracking-tight text-[#1D1D1F]">
            Code review,<br />
            <span className="text-[#0071E3]">automated.</span>
          </h1>
          <p className="text-2xl text-[#86868B] font-normal leading-relaxed max-w-lg">
            GitHub App that reviews every pull request instantly with AI—no setup, no friction.
          </p>
          <div className="flex items-center gap-4 mt-2">
            <a
              href="https://github.com/apps/codin-cool"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2 bg-[#0071E3] text-white font-medium px-7 py-3.5 rounded-full text-base hover:bg-[#0077ED] transition-colors"
            >
              <GithubIcon size={18} />
              Get Started Free
            </a>
            <a href="#features" className="text-[#86868B] text-base font-medium hover:text-[#1D1D1F] transition-colors px-4">
              See features →
            </a>
          </div>
        </motion.div>
      </section>

      {/* Feature bento */}
      <section id="features" className="max-w-5xl mx-auto px-6 pb-40">
        <div className="grid grid-cols-3 gap-4">
          {features.map((f) => (
            <FeatureCard key={f.title} {...f} />
          ))}
        </div>
      </section>

      {/* How it works */}
      <section id="how" className="max-w-3xl mx-auto px-6 pb-40 text-center">
        <h2 className="text-4xl font-bold tracking-tight text-[#1D1D1F] mb-4">How it works</h2>
        <p className="text-[#86868B] text-lg mb-16">Three steps from zero to automated reviews.</p>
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
                backgroundColor: "rgba(255,255,255,0.4)",
                border: "1px solid rgba(255,255,255,0.5)",
                boxShadow: "0 4px 32px rgba(0,0,0,0.06)",
              }}
            >
              <span className="text-[#0071E3] font-bold text-lg shrink-0 mt-0.5">{step}</span>
              <div>
                <h3 className="text-[#1D1D1F] font-semibold text-lg">{title}</h3>
                <p className="text-[#86868B] text-base mt-1 leading-relaxed">{body}</p>
              </div>
            </motion.div>
          ))}
        </div>
      </section>

      {/* Footer */}
      <footer
        className="w-full px-10 py-7 flex items-center justify-between"
        style={{
          backdropFilter: "blur(40px) saturate(180%)",
          backgroundColor: "rgba(255,255,255,0.4)",
          borderTop: "1px solid rgba(255,255,255,0.5)",
        }}
      >
        <span className="text-[#86868B] text-sm">© 2026 codin-cool</span>
        <div className="flex items-center gap-5">
          <a href="https://github.com/lakshinkhurana/codin-cool" target="_blank" rel="noopener noreferrer"
            className="text-[#86868B] hover:text-[#1D1D1F] transition-colors">
            <GithubIcon size={18} />
          </a>
          <a href="#" className="text-[#86868B] hover:text-[#1D1D1F] transition-colors">
            <X size={18} />
          </a>
          <a href="#" className="text-[#86868B] hover:text-[#1D1D1F] transition-colors">
            <LinkedinIcon size={18} />
          </a>
        </div>
      </footer>
    </div>
  );
}
