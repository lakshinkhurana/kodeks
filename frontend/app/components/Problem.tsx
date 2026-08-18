"use client";

import { motion } from "framer-motion";

export default function Problem() {
  return (
    <section id="problem" className="py-[var(--section-py)] px-6 border-t border-[var(--border-subtle)]">
      <div className="max-w-[var(--container-max)] mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.5 }}
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            Traditional AI review is blind.
          </h2>
          <p className="text-lg text-[var(--text-secondary)] max-w-2xl mx-auto">
            Most AI code reviewers only see the diff. They miss the context that matters.
          </p>
        </motion.div>

        <div className="grid md:grid-cols-2 gap-8">
          {/* Traditional AI */}
          <motion.div
            initial={{ opacity: 0, x: -20 }}
            whileInView={{ opacity: 1, x: 0 }}
            viewport={{ once: true }}
            transition={{ duration: 0.5 }}
            className="p-6 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)]"
          >
            <div className="text-sm font-medium text-[var(--code-red)] mb-4 uppercase tracking-wide">
              What most AI reviewers see
            </div>
            <div className="font-mono text-sm leading-6 text-gray-400 bg-gray-900 p-4 rounded-md border border-gray-800 overflow-x-auto">
              <span className="text-red-500">- func processUser(id string) {'{'}</span>
              <br />
              <span className="text-green-500">+ func processUser(id string, ctx context.Context) {'{'}</span>
              <br />
              {'  '}user, err := db.GetUser(id)
              <br />
              <span className="text-gray-600">// AI comment: "Consider adding context parameter"</span>
            </div>
            <p className="mt-4 text-sm text-[var(--text-tertiary)]">
              Sees only lines changed. Misses: what other functions call this, whether context is already available upstream, existing error handling patterns.
            </p>
          </motion.div>

          {/* Codin-Cool */}
          <motion.div
            initial={{ opacity: 0, x: 20 }}
            whileInView={{ opacity: 1, x: 0 }}
            viewport={{ once: true }}
            transition={{ duration: 0.5, delay: 0.1 }}
            className="p-6 rounded-lg border border-[var(--border-default)] bg-[var(--bg-surface)] relative"
          >
            <div className="absolute -top-3 left-4 px-3 py-1 bg-[var(--code-green)] text-[var(--bg-primary)] text-xs font-medium rounded-full">
              Codin-Cool
            </div>
            <div className="mt-2 font-mono text-[13px] leading-6 text-[var(--text-secondary)] bg-[var(--bg-code)] p-4 rounded-md border border-[var(--border-subtle)] overflow-x-auto">
              <span className="text-[var(--code-comment)]">// Analyzing call graph...</span>
              {"\n"}
              <span className="text-[var(--text-tertiary)]">// Found: processUser called by 3 handlers</span>
              {"\n"}
              <span className="text-[var(--text-tertiary)]">// All callers already pass context</span>
              {"\n"}
              {"\n"}
              <span className="text-[var(--code-green)]">+ func processUser(id string, ctx context.Context) </span>
            </div>
            <p className="mt-4 text-sm text-[var(--text-primary)]">
              Understands the full call graph. Knows upstream callers, existing patterns, and whether the change fits the codebase.
            </p>
          </motion.div>
        </div>
      </div>
    </section>
  );
}
