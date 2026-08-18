"use client";

import { useRef } from "react";

const codeExample = `func calculateTotal(items []Item) float64 {
  total := 0.0
  for _, item := range items {
    total += item.Price * float64(item.Quantity)
  }
  return total
}

func validateOrder(o *Order) error {
  if o.Total <= 0 {
    return errors.New("invalid total")
  }
  // BUG: Should check o.Items nil before iterating
  for _, item := range o.Items {
    if item.Quantity < 1 {
      return errors.New("invalid quantity")
    }
  }
  return nil
}`;

const reviewComments = [
  {
    file: "order.go",
    line: 12,
    type: "bug",
    message: "Potential nil pointer dereference: o.Items could be nil here. Add nil check before ranging.",
  },
  {
    file: "order.go",
    line: 4,
    type: "suggestion",
    message: "Consider using a fixed-point decimal library instead of float64 for currency calculations.",
  },
];

export default function ProductPreview() {
  const scrollRef = useRef<HTMLDivElement>(null);

  return (
    <div className="relative w-full max-w-2xl">
      {/* Window chrome */}
      <div className="rounded-t-lg bg-[var(--bg-elevated)] border border-[var(--border-subtle)] border-b-0 px-4 py-2.5 flex items-center gap-2">
        <div className="w-3 h-3 rounded-full bg-[var(--code-red)]" />
        <div className="w-3 h-3 rounded-full bg-[var(--code-yellow)]" />
        <div className="w-3 h-3 rounded-full bg-[var(--code-green)]" />
        <span className="ml-3 text-[12px] text-[var(--text-tertiary)] font-mono">codin-cool — PR #247</span>
      </div>

      {/* Code panel */}
      <div
        ref={scrollRef}
        className="bg-[var(--bg-code)] border border-[var(--border-subtle)] rounded-b-lg overflow-x-auto"
      >
        <div className="p-4 min-w-max">
          {/* File tabs */}
          <div className="flex items-center gap-1 mb-4">
            <div className="px-3 py-1.5 bg-[var(--bg-surface)] border border-[var(--border-default)] rounded-t-md text-[12px] font-mono text-[var(--text-primary)] border-b-0">
              order.go
            </div>
            <div className="px-3 py-1.5 text-[12px] font-mono text-[var(--text-tertiary)]">
              validator.go
            </div>
            <div className="px-3 py-1.5 text-[12px] font-mono text-[var(--text-tertiary)]">
              models.go
            </div>
          </div>

          {/* Code with line numbers */}
          <div className="flex">
            <div className="pr-4 text-right text-[12px] font-mono text-[var(--text-tertiary)] leading-6 select-none">
              {[...Array(14)].map((_, i) => (
                <div key={i}>{i + 1}</div>
              ))}
            </div>
            <pre className="text-[12px] font-mono leading-6">
              <code className="text-[var(--text-primary)]">{codeExample}</code>
            </pre>
          </div>

          {/* Review comments */}
          <div className="mt-4 pt-4 border-t border-[var(--border-subtle)] space-y-3">
            {reviewComments.map((comment, i) => (
              <div
                key={i}
                className="flex gap-3 p-3 rounded-md bg-[var(--bg-surface)] border border-[var(--border-subtle)]"
              >
                <div className={`shrink-0 w-2 h-2 rounded-full mt-1.5 ${
                  comment.type === "bug" ? "bg-[var(--code-red)]" : "bg-[var(--code-blue)]"
                }`} />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 mb-1">
                    <span className="text-[12px] font-mono text-[var(--text-tertiary)]">
                      {comment.file}:{comment.line}
                    </span>
                    <span className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded ${
                      comment.type === "bug"
                        ? "bg-[var(--code-red)]/10 text-[var(--code-red)]"
                        : "bg-[var(--code-blue)]/10 text-[var(--code-blue)]"
                    }`}>
                      {comment.type}
                    </span>
                  </div>
                  <p className="text-[13px] text-[var(--text-secondary)] leading-relaxed">
                    {comment.message}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* AI Context indicator */}
      <div className="absolute -bottom-6 left-1/2 -translate-x-1/2 flex items-center gap-2 px-3 py-1.5 bg-[var(--bg-surface)] border border-[var(--border-subtle)] rounded-full text-[11px] text-[var(--text-tertiary)]">
        <span className="w-1.5 h-1.5 rounded-full bg-[var(--code-green)] animate-pulse" />
        <span className="font-mono">Analyzed 3 files • 247 context tokens</span>
      </div>
    </div>
  );
}