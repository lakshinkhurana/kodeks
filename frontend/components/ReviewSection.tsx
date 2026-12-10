"use client";

import { useState, type FC, type ReactNode } from "react";

interface ReviewScenario {
  id: string;
  tabLabel: string;
  prNumber: string;
  filePath: string;
  title: string;
  bodyMain: ReactNode;
  bodySecondary: ReactNode;
  traceLines: Array<{ text: string; isError?: boolean; isPrimary?: boolean }>;
  lines: Array<{
    oldLine?: number;
    newLine?: number;
    sign?: "+" | "-" | " ";
    content: string;
    type: "context" | "delete" | "add";
  }>;
}

const SCENARIOS: ReviewScenario[] = [
  {
    id: "socket-pool",
    tabLabel: "Socket retry",
    prNumber: "Sample PR #892",
    filePath: "transport/socket_pool.py",
    title: "Retry scheduled after close",
    bodyMain: (
      <>
        Scheduling a retry after{" "}
        <code className="font-label-code text-primary-fixed bg-surface-container-lowest px-1 py-0.5">
          socket.close()
        </code>{" "}
        can pass a closed socket to the retry worker.
      </>
    ),
    bodySecondary: (
      <>
        The dependency graph links this change to{" "}
        <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">
          AsyncSocketRetry.schedule()
        </code>
        , which expects an open socket. Pass it connection settings so the worker can open a new socket.
      </>
    ),
    traceLines: [
      { text: "→ SocketRegistry.close_all()" },
      { text: "↳ ConnectionPool.drain():145", isPrimary: true },
      { text: "↳ AsyncSocketRetry.schedule()", isError: true },
    ],
    lines: [
      {
        oldLine: 142,
        newLine: 142,
        type: "context",
        content: "    async def drain(self, socket):",
      },
      {
        oldLine: 143,
        newLine: 143,
        type: "context",
        content: "        await socket.flush()",
      },
      {
        oldLine: 144,
        sign: "-",
        type: "delete",
        content: "        await socket.close_gracefully()",
      },
      {
        newLine: 144,
        sign: "+",
        type: "add",
        content: "        socket.close()",
      },
      {
        newLine: 145,
        sign: "+",
        type: "add",
        content: "        self.retry.schedule(socket)",
      },
      {
        oldLine: 145,
        newLine: 146,
        type: "context",
        content: "        self.telemetry.report_close()",
      },
    ],
  },
  {
    id: "async-sync",
    tabLabel: "Async contract",
    prNumber: "Sample PR #63",
    filePath: "services/order_service.py",
    title: "ASYNC/SYNC SAFETY VIOLATION",
    bodyMain: (
      <>
        CRITICAL: You are attempting to <code className="font-label-code text-primary-fixed bg-surface-container-lowest px-1 py-0.5">await</code>{" "}
        <code className="font-label-code text-primary-fixed bg-surface-container-lowest px-1 py-0.5">self.tax_calculator.compute_total_with_tax</code>, but the callee contract explicitly defines it as synchronous (<code className="font-label-code text-primary-fixed bg-surface-container-lowest px-1 py-0.5">is_async=False</code>).
      </>
    ),
    bodySecondary: (
      <>
        In <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">pricing/tax.py:40</code>, this method returns a plain float without returning an awaitable coroutine. A diff-only reviewer misses this invariant; executing this line triggers an immediate <code className="font-label-code text-error bg-surface-container-lowest px-1 py-0.5">TypeError: object float can&apos;t be used in &apos;await&apos; expression</code>.
      </>
    ),
    traceLines: [
      { text: "→ pricing/tax.py:40 [def compute_total_with_tax]" },
      { text: "↳ services/order_service.py:109 [await compute_total...]", isPrimary: true },
      { text: "↳ runtime/asyncio:412 [TypeError: float is not awaitable]", isError: true },
    ],
    lines: [
      {
        oldLine: 107,
        newLine: 107,
        type: "context",
        content: "    # Compute final order settlement with regional tax",
      },
      {
        oldLine: 108,
        newLine: 108,
        type: "context",
        content: "    base_amount = order.subtotal - discount_amount",
      },
      {
        oldLine: 109,
        sign: "-",
        type: "delete",
        content: "    final_total = self.tax_calculator.compute_total_with_tax(base_amount)",
      },
      {
        newLine: 109,
        sign: "+",
        type: "add",
        content: "    final_total = await self.tax_calculator.compute_total_with_tax(base_amount)",
      },
      {
        oldLine: 110,
        newLine: 110,
        type: "context",
        content: "    return OrderResult(order_id=order.id, total=final_total)",
      },
    ],
  },
  {
    id: "security-eval",
    tabLabel: "Unsafe evaluation",
    prNumber: "Sample PR #63",
    filePath: "inventory/service.py",
    title: "CRITICAL CODE EXECUTION INJECTION",
    bodyMain: (
      <>
        Using <code className="font-label-code text-error bg-surface-container-lowest px-1 py-0.5">eval()</code> with client-supplied expression strings is a critical Remote Code Execution vulnerability.
      </>
    ),
    bodySecondary: (
      <>
        Downstream caller <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">controllers/catalog.py:52</code> exposes query parameters directly to this method without tokenization or AST validation. Use an authenticated catalog schema query or a deterministic operator whitelist instead of dynamic Python runtime evaluation.
      </>
    ),
    traceLines: [
      { text: "→ controllers/catalog.py:52 [request.query_params]" },
      { text: "↳ inventory/service.py:69 [eval(expression)]", isPrimary: true },
      { text: "↳ RCE Vulnerability [Arbitrary Bytecode Execution]", isError: true },
    ],
    lines: [
      {
        oldLine: 67,
        newLine: 67,
        type: "context",
        content: "def evaluate_stock_expression(self, expression: str) -> bool:",
      },
      {
        oldLine: 68,
        newLine: 68,
        type: "context",
        content: '    """Evaluate dynamic stock threshold logic."""',
      },
      {
        newLine: 69,
        sign: "+",
        type: "add",
        content: "    # WARNING: unsafe evaluation",
      },
      {
        newLine: 70,
        sign: "+",
        type: "add",
        content: "    return bool(eval(expression))",
      },
      {
        oldLine: 69,
        newLine: 71,
        type: "context",
        content: "    return False",
      },
    ],
  },
];

export const ReviewSection: FC = () => {
  const [activeScenarioId, setActiveScenarioId] = useState(SCENARIOS[0].id);
  const [wrapLines, setWrapLines] = useState(true);
  const scenario = SCENARIOS.find((s) => s.id === activeScenarioId) || SCENARIOS[0];
  const additions = scenario.lines.filter((line) => line.type === "add").length;
  const deletions = scenario.lines.filter((line) => line.type === "delete").length;

  return (
    <section
      id="review"
      aria-labelledby="review-heading"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 bg-surface-container-lowest/80"
    >
      <div className="max-w-5xl mx-auto flex flex-col gap-space-lg w-full">
        <h2 id="review-heading" className="font-headline-lg text-3xl md:text-4xl font-bold text-primary tracking-tight">
          Review example
        </h2>

        <div role="group" aria-label="Review example" className="flex flex-wrap items-center gap-2">
          {SCENARIOS.map((s) => {
            const isActive = s.id === activeScenarioId;
            return (
              <button
                key={s.id}
                type="button"
                aria-pressed={isActive}
                aria-controls="review-example-panel"
                onClick={() => setActiveScenarioId(s.id)}
                className={`font-label-code text-sm min-h-11 px-3 py-1.5 transition-colors border ${
                  isActive
                    ? "bg-surface-container border-primary-fixed text-primary-fixed shadow-[0_0_10px_rgba(212,255,0,0.15)]"
                    : "bg-surface-container-lowest border-outline-variant/40 text-on-surface-variant hover:text-on-surface hover:border-outline"
                }`}
              >
                {s.tabLabel}
              </button>
            );
          })}
        </div>

        <div id="review-example-panel" className="w-full border border-outline-variant/60 bg-surface-container-low">
          <div className="bg-surface-container px-4 md:px-space-md py-space-sm border-b border-outline-variant/30 flex flex-wrap justify-between items-center gap-space-sm">
            <div className="flex items-center gap-space-sm flex-wrap">
              <span className="font-label-meta text-xs text-primary-fixed bg-surface-container-highest px-space-xs py-0.5 font-semibold">
                {scenario.prNumber}
              </span>
              <span className="font-label-code text-xs md:text-sm text-primary font-semibold [overflow-wrap:anywhere]">
                {scenario.filePath}
              </span>
            </div>
            <div className="flex items-center gap-4 font-label-code text-xs text-secondary-fixed flex-wrap">
              <span aria-hidden="true">+{additions} / −{deletions}</span>
              <span className="sr-only">{additions} added, {deletions} deleted</span>
              <label className="flex items-center gap-2 min-h-11">
                <input
                  type="checkbox"
                  checked={wrapLines}
                  onChange={(event) => setWrapLines(event.target.checked)}
                  className="accent-primary-fixed"
                />
                Wrap lines
              </label>
            </div>
          </div>

          <div
            role="region"
            aria-label="Example code diff"
            tabIndex={wrapLines ? undefined : 0}
            className="font-label-code text-xs md:text-sm overflow-x-auto w-full focus-visible:outline focus-visible:-outline-offset-2 focus-visible:outline-primary-fixed"
          >
            <div className={wrapLines ? "w-full" : "w-max min-w-full"}>
              {scenario.lines.map((line, idx) => {
                const isDel = line.type === "delete";
                const isAdd = line.type === "add";
                return (
                  <div
                    key={idx}
                    className={`flex items-stretch ${
                      isDel
                        ? "bg-error-container/20 border-l-2 border-error"
                        : isAdd
                        ? "bg-primary-fixed/5 border-l-2 border-primary-fixed"
                        : "border-l-2 border-transparent bg-surface-container-lowest/40"
                    }`}
                  >
                    <span
                      className={`w-10 sm:w-12 py-1 px-2 text-right select-none border-r border-outline-variant/20 shrink-0 ${
                        isDel
                          ? "text-error bg-error-container/30"
                          : "text-on-surface-variant bg-surface-container-low/50"
                      }`}
                    >
                      {line.oldLine ?? ""}
                    </span>
                    <span
                      className={`w-10 sm:w-12 py-1 px-2 text-right select-none border-r border-outline-variant/20 shrink-0 ${
                        isAdd
                          ? "text-primary-fixed bg-primary-fixed/10"
                          : "text-on-surface-variant bg-surface-container-low/50"
                      }`}
                    >
                      {line.newLine ?? ""}
                    </span>
                    <span
                      className={`w-6 py-1 text-center font-bold select-none shrink-0 ${
                        isDel
                          ? "text-error"
                          : isAdd
                          ? "text-primary-fixed"
                          : "text-on-surface-variant"
                      }`}
                    >
                      {line.sign ?? " "}
                    </span>
                    <code
                      className={`min-w-0 py-1 px-space-sm font-label-code ${wrapLines ? "whitespace-pre-wrap [overflow-wrap:anywhere]" : "whitespace-pre"} ${
                        isDel
                          ? "text-error line-through"
                          : isAdd
                          ? "text-primary"
                          : "text-secondary-fixed"
                      }`}
                    >
                      {line.content}
                    </code>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="m-space-xs sm:m-space-md border border-primary-fixed bg-surface-container-highest p-space-sm sm:p-space-md relative shadow-2xl">
            <div className="flex flex-wrap items-center justify-between pb-space-xs border-b border-outline-variant/40 mb-space-sm gap-2">
              <div className="flex items-center gap-space-sm flex-wrap">
                <span className="bg-primary-fixed text-on-primary-fixed font-label-meta px-1.5 py-0.5 font-bold uppercase tracking-wider text-[10px]">
                  SAMPLE COMMENT
                </span>
                <span className="font-label-meta text-[11px] md:text-label-meta text-primary uppercase tracking-wider font-semibold">
                  {scenario.title}
                </span>
              </div>
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-space-md">
              <div className="lg:col-span-8 min-w-0 flex flex-col gap-space-xs [overflow-wrap:anywhere]">
                <p className="font-body-md text-sm md:text-body-md text-primary font-medium">
                  {scenario.bodyMain}
                </p>
                <p className="font-body-md text-sm md:text-body-md text-secondary-fixed font-light leading-relaxed">
                  {scenario.bodySecondary}
                </p>
              </div>

              <div className="lg:col-span-4 bg-surface-container-lowest p-space-sm border border-outline-variant/30 flex flex-col justify-between gap-space-xs">
                <h3 className="font-label-meta text-xs text-secondary-fixed font-semibold mb-space-xs">
                  Hierarchy trace
                </h3>
                <ul className="font-label-code text-xs flex flex-col gap-1 text-secondary-fixed [overflow-wrap:anywhere]">
                  {scenario.traceLines.map((trace, i) => (
                    <li
                      key={i}
                      className={
                        trace.isError
                          ? "text-error font-bold"
                          : trace.isPrimary
                          ? "text-primary"
                          : ""
                      }
                    >
                      {trace.text}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
