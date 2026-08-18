"use client";

import { motion } from "framer-motion";

const mockDiff = ` func validatePayment(p *Payment) error {
   if p.Amount <= 0 {
     return errors.New("amount must be positive")
   }
   if p.Currency == "" {
     return errors.New("currency required")
   }
-  if p.Status != "pending" {
+  if p.Status != "pending" && p.Status != "authorized" {
     return errors.New("invalid status")
   }
   return nil
 }`;

const comments = [
  {
    avatar: "CC",
    author: "Codin-Cool",
    time: "2 minutes ago",
    body: "Good catch on the status validation. However, consider using a constant for valid statuses instead of magic strings.",
    suggestion: `// Better approach:
const (
  StatusPending   = "pending"
  StatusAuthorized = "authorized"
)

func validatePayment(p *Payment) error {
  validStatuses := map[string]bool{
    StatusPending: true,
    StatusAuthorized: true,
  }
  if !validStatuses[p.Status] {
    return errors.New("invalid status")
  }
  return nil
}`,
  },
  {
    avatar: "CC",
    author: "Codin-Cool",
    time: "2 minutes ago",
    body: "Nit: The error messages here don't include which field failed. This makes debugging harder in production.",
  },
];

export default function ReviewExample() {
  return (
    <section id="example" className="py-[var(--section-py)] px-6 border-t border-[var(--border-subtle)]">
      <div className="max-w-[var(--container-max)] mx-auto">
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.5 }}
          className="text-center mb-16"
        >
          <h2 className="text-3xl sm:text-4xl font-bold tracking-tight mb-4">
            Reviews that teach, not just critique.
          </h2>
          <p className="text-lg text-[var(--text-secondary)]">
            Inline comments include context, suggestions, and code improvements.
          </p>
        </motion.div>

        <motion.div
          initial={{ opacity: 0, y: 20 }}
          whileInView={{ opacity: 1, y: 0 }}
          viewport={{ once: true }}
          transition={{ duration: 0.6 }}
          className="rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-elevated)] overflow-hidden"
        >
          {/* Header */}
          <div className="px-6 py-4 border-b border-[var(--border-subtle)] flex items-center justify-between">
            <div className="flex items-center gap-3">
              <div className="w-8 h-8 rounded-full bg-[var(--code-green)] flex items-center justify-center text-[12px] font-bold text-[var(--bg-primary)]">
                CC
              </div>
              <div>
                <div className="text-sm font-medium">Codin-Cool reviewed <span className="text-[var(--code-blue)]">payment.go</span></div>
                <div className="text-xs text-[var(--text-tertiary)]">2 comments • 3 files changed</div>
              </div>
            </div>
            <div className="flex items-center gap-2 text-xs text-[var(--text-tertiary)]">
              <span className="w-2 h-2 rounded-full bg-[var(--code-green)] animate-pulse" />
              AI Review
            </div>
          </div>

          {/* Diff */}
          <div className="border-b border-[var(--border-subtle)] p-6 bg-[var(--bg-code)] overflow-x-auto">
            <div className="flex text-[12px] font-mono">
              <div className="pr-4 text-right text-[var(--text-tertiary)] select-none">
                <div>12</div>
                <div>13</div>
                <div>14</div>
                <div>15</div>
                <div>16</div>
              </div>
              <pre className="text-[var(--text-secondary)] whitespace-pre">{mockDiff}</pre>
            </div>
          </div>

          {/* Comments */}
          <div className="divide-y divide-[var(--border-subtle)]">
            {comments.map((comment, i) => (
              <div key={i} className="p-6">
                <div className="flex items-start gap-3">
                  <div className="w-8 h-8 rounded-full bg-[var(--code-green)] flex items-center justify-center text-[11px] font-bold text-[var(--bg-primary)] shrink-0">
                    {comment.avatar}
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 mb-2">
                      <span className="text-sm font-medium">{comment.author}</span>
                      <span className="text-xs text-[var(--text-tertiary)]">{comment.time}</span>
                    </div>
                    <p className="text-sm text-[var(--text-secondary)] leading-relaxed mb-3">
                      {comment.body}
                    </p>
                    {comment.suggestion && (
                      <div className="p-3 rounded-md bg-[var(--bg-code)] border border-[var(--border-subtle)]">
                        <div className="text-[10px] uppercase tracking-wide text-[var(--text-tertiary)] mb-2">Suggested code</div>
                        <pre className="text-[11px] font-mono text-[var(--text-secondary)] overflow-x-auto">
                          {comment.suggestion}
                        </pre>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </motion.div>
      </div>
    </section>
  );
}