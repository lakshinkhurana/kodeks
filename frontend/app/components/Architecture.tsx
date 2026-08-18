"use client";

import { motion } from "framer-motion";

export default function Architecture() {
  return (
    <section className="py-[var(--section-py)] px-6 border-t border-[var(--border-subtle)] bg-[var(--bg-elevated)]">
      <div className="max-w-[var(--container-max)] mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.5 }}
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            Intelligence, not just tokens.
          </h2>
          <p className="text-lg text-[var(--text-secondary)] max-w-2xl mx-auto">
            Codin-Cool builds a complete understanding of your codebase before reviewing.
          </p>
        </motion.div>

        {/* Visual call graph */}
        <motion.div
          initial={{ opacity: 0, scale: 0.98 }}
          whileInView={{ opacity: 1, scale: 1 }}
          viewport={{ once: true }}
          transition={{ duration: 0.6 }}
          className="p-8 rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-code)] overflow-x-auto"
        >
          <div className="min-w-max flex flex-col items-center gap-6">
            {/* PR node */}
            <div className="px-4 py-2 rounded-md border border-[var(--code-blue)] bg-[var(--code-blue)]/10 text-[var(--code-blue)] text-sm font-mono">
              Pull Request #247
            </div>

            <div className="w-px h-6 bg-[var(--border-default)]" />

            {/* Arrow */}
            <div className="text-[var(--text-tertiary)] text-xs">analyzes</div>

            {/* Codebase context */}
            <div className="flex items-start gap-8">
              {/* Files */}
              <div className="flex flex-col items-center gap-2">
                <div className="text-[10px] uppercase tracking-wide text-[var(--text-tertiary)] mb-1">Files</div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                  order.go
                </div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                  validator.go
                </div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                  models.go
                </div>
              </div>

              {/* Functions */}
              <div className="flex flex-col items-center gap-2">
                <div className="text-[10px] uppercase tracking-wide text-[var(--text-tertiary)] mb-1">Functions</div>
                <div className="flex gap-2">
                  <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                    calculateTotal
                  </div>
                  <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                    validateOrder
                  </div>
                </div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)]">
                  processUser
                </div>
              </div>

              {/* Call graph */}
              <div className="flex flex-col items-center gap-2">
                <div className="text-[10px] uppercase tracking-wide text-[var(--text-tertiary)] mb-1">Call Graph</div>
                <div className="text-[11px] font-mono text-[var(--text-tertiary)] leading-relaxed">
                  <div>validateOrder → calculateTotal</div>
                  <div>validateOrder → checkStock</div>
                  <div>processUser → validateOrder</div>
                  <div>processUser → getUserPermissions</div>
                </div>
              </div>

              {/* Docs */}
              <div className="flex flex-col items-center gap-2">
                <div className="text-[10px] uppercase tracking-wide text-[var(--text-tertiary)] mb-1">Context</div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)] max-w-[150px] truncate">
                  README.md
                </div>
                <div className="px-3 py-1.5 rounded border border-[var(--border-subtle)] bg-[var(--bg-surface)] text-[12px] font-mono text-[var(--text-secondary)] max-w-[150px] truncate">
                  api-docs/
                </div>
              </div>
            </div>

            <div className="w-px h-6 bg-[var(--border-default)]" />

            {/* LLM */}
            <div className="px-4 py-2 rounded-md border border-[var(--code-purple)] bg-[var(--code-purple)]/10 text-[var(--code-purple)] text-sm font-mono">
              LLM with full context
            </div>
          </div>
        </motion.div>

        <p className="mt-6 text-center text-sm text-[var(--text-tertiary)]">
          Every review includes: changed files, function definitions, call relationships, and relevant documentation.
        </p>
      </div>
    </section>
  );
}