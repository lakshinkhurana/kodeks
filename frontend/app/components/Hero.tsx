"use client";

import { motion } from "framer-motion";
import ProductPreview from "./ProductPreview";

const GithubIcon = ({ size = 18 }: { size?: number }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor">
    <path d="M12 2C6.477 2 2 6.477 2 12c0 4.418 2.865 8.166 6.839 9.489.5.092.682-.217.682-.482 0-.237-.009-.868-.013-1.703-2.782.604-3.369-1.342-3.369-1.342-.454-1.154-1.11-1.462-1.11-1.462-.908-.62.069-.608.069-.608 1.003.07 1.531 1.03 1.531 1.03.892 1.529 2.341 1.087 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.11-4.555-4.943 0-1.091.39-1.984 1.029-2.683-.103-.253-.446-1.27.098-2.647 0 0 .84-.269 2.75 1.025A9.578 9.578 0 0 1 12 6.836a9.59 9.59 0 0 1 2.504.337c1.909-1.294 2.747-1.025 2.747-1.025.546 1.377.203 2.394.1 2.647.64.699 1.028 1.592 1.028 2.683 0 3.842-2.339 4.687-4.566 4.935.359.309.678.919.678 1.852 0 1.336-.012 2.415-.012 2.743 0 .267.18.578.688.48C19.138 20.163 22 16.418 22 12c0-5.523-4.477-10-10-10z" />
  </svg>
);

export default function Hero() {
  return (
    <section className="pt-40 pb-32 px-6">
      <div className="max-w-[var(--container-max)] mx-auto flex flex-col lg:flex-row items-center justify-between gap-16">

        {/* Left: Text */}
        <div className="flex-1 max-w-xl text-center lg:text-left">
          <motion.h1
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5 }}
            className="text-4xl sm:text-5xl lg:text-6xl font-bold tracking-tight leading-[1.1] mb-6"
          >
            AI code review that{" "}
            <span className="editorial-italic text-[var(--text-secondary)]">understands</span>{" "}
            your codebase.
          </motion.h1>

          <motion.p
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.1 }}
            className="text-lg text-[var(--text-secondary)] leading-relaxed mb-8"
          >
            Codin-Cool analyzes pull requests with full repository context—not just isolated diffs.
            It understands function relationships, call graphs, and surrounding code to provide
            reviews that actually help.
          </motion.p>

          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.2 }}
            className="flex flex-col sm:flex-row items-center gap-4 justify-center lg:justify-start"
          >
            <a
              href="https://github.com/apps/codin-cool"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2 bg-[var(--text-primary)] text-[var(--bg-primary)] font-medium px-6 py-3 rounded-md hover:bg-[var(--accent-muted)] transition-colors"
            >
              <GithubIcon size={18} />
              Get Started
            </a>
            <a
              href="https://github.com/lakshinkhurana/codin-cool"
              target="_blank"
              rel="noopener noreferrer"
              className="flex items-center gap-2 text-[var(--text-secondary)] hover:text-[var(--text-primary)] text-sm px-4 py-3 transition-colors"
            >
              <GithubIcon size={16} />
              View on GitHub
            </a>
          </motion.div>
        </div>

        {/* Right: Product Preview */}
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.3 }}
          className="hero-product-preview flex-1 flex justify-center lg:justify-end"
        >
          <ProductPreview />
        </motion.div>
      </div>
    </section>
  );
}
