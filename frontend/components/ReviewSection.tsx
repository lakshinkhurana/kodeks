"use client";

import { useState, type FC, type ReactNode } from "react";

interface ReviewScenario {
  id: string;
  tabLabel: string;
  prNumber: string;
  filePath: string;
  parser: string;
  diffSummary: string;
  confidence: string;
  title: string;
  bodyMain: ReactNode;
  bodySecondary: ReactNode;
  traceLines: Array<{ text: string; isError?: boolean; isPrimary?: boolean }>;
  badges: string[];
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
    tabLabel: "PR #892 // TS_GO_CORE",
    prNumber: "PULL REQUEST #892",
    filePath: "src/transport/socket_pool.ts",
    parser: "AST_PARSER: TS_GO_CORE",
    diffSummary: "SEMANTIC_DIFF: 4 ADDS // 1 DEL",
    confidence: "CONFIDENCE: 98.7%",
    title: "POTENTIAL REGRESSION DETECTED",
    bodyMain: (
      <>
        This retry path executes after{" "}
        <code className="font-label-code text-primary-fixed bg-surface-container-lowest px-1 py-0.5">
          connection.close()
        </code>{" "}
        has already finalized downstream file descriptors.
      </>
    ),
    bodySecondary: (
      <>
        The surrounding repository context dictates that{" "}
        <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">
          src/network/pool.ts
        </code>{" "}
        assumes active handle reservation until the next epoch cycle. Calling{" "}
        <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">
          queueAsyncRetry()
        </code>{" "}
        post-closure triggers an unhandled rejection in{" "}
        <code className="font-label-code text-secondary-fixed-dim bg-surface-container-lowest px-1 py-0.5">
          src/transport/socket.ts:89
        </code>
        .
      </>
    ),
    traceLines: [
      { text: "→ src/network/pool.ts:24" },
      { text: "↳ src/transport/socket_pool.ts:145", isPrimary: true },
      { text: "↳ src/transport/socket.ts:89 [PANIC]", isError: true },
    ],
    badges: ["INVARIANT BROKEN", "THREAD_UNSAFE"],
    lines: [
      {
        oldLine: 142,
        newLine: 142,
        type: "context",
        content: "export async function drainSocket(socket: ManagedSocket): Promise<void> {",
      },
      {
        oldLine: 143,
        newLine: 143,
        type: "context",
        content: "  await socket.flushBuffer();",
      },
      {
        oldLine: 144,
        sign: "-",
        type: "delete",
        content: "  await socket.terminateGraceful();",
      },
      {
        newLine: 144,
        sign: "+",
        type: "add",
        content: "  socket.connection.close();",
      },
      {
        newLine: 145,
        sign: "+",
        type: "add",
        content: "  this.queueAsyncRetry(socket.id);",
      },
      {
        oldLine: 145,
        newLine: 146,
        type: "context",
        content: "}",
      },
    ],
  },
  {
    id: "async-sync",
    tabLabel: "PR #63 // SOT ASYNC SAFETY",
    prNumber: "PULL REQUEST #63",
    filePath: "services/order_service.py",
    parser: "AST_PARSER: PYTHON_SOT",
    diffSummary: "SEMANTIC_DIFF: 1 ADD // CROSS-FILE CONTRACT",
    confidence: "CONFIDENCE: 99.4%",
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
    badges: ["TYPE_ERROR_PREVENTED", "CALLEE_CONTRACT_VERIFIED"],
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
    tabLabel: "PR #63 // SECURITY AUDIT",
    prNumber: "PULL REQUEST #63",
    filePath: "inventory/service.py",
    parser: "AST_PARSER: PYTHON_SECURITY",
    diffSummary: "SEMANTIC_DIFF: 3 ADDS // RCE VULNERABILITY",
    confidence: "CONFIDENCE: 99.8%",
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
    badges: ["CRITICAL_SECURITY", "RCE_BLOCKED"],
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
  const [activeScenarioId, setActiveScenarioId] = useState<string>("socket-pool");
  const scenario = SCENARIOS.find((s) => s.id === activeScenarioId) || SCENARIOS[0];

  return (
    <section
      id="review"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 bg-surface-container-lowest/80 overflow-hidden"
    >
      <div className="max-w-5xl mx-auto flex flex-col gap-space-xl w-full">
        {/* Coordinate Header */}
        <div className="flex items-center justify-between border-b border-outline-variant/30 pb-space-xs">
          <span className="font-label-meta text-label-meta text-primary-fixed uppercase tracking-widest">
            [AXIS // 04 — SURGICAL PR SPECIFICATION]
          </span>
          <span className="font-label-code text-[11px] md:text-label-code text-on-surface-variant">
            MUTATION_TRACE // PR_HASH: 0x9CE81
          </span>
        </div>

        {/* Interactive Scenario Tabs */}
        <div className="flex flex-wrap items-center gap-2 border-b border-outline-variant/30 pb-3">
          <span className="font-label-meta text-[10px] text-on-surface-variant uppercase tracking-wider mr-2">
            AUDIT CASE:
          </span>
          {SCENARIOS.map((s) => {
            const isActive = s.id === activeScenarioId;
            return (
              <button
                key={s.id}
                type="button"
                onClick={() => setActiveScenarioId(s.id)}
                data-reticle={`[TRACE // ${s.id}]`}
                className={`font-label-code text-xs px-3 py-1.5 transition-all flex items-center gap-2 border ${
                  isActive
                    ? "bg-surface-container border-primary-fixed text-primary-fixed shadow-[0_0_10px_rgba(212,255,0,0.15)]"
                    : "bg-surface-container-lowest border-outline-variant/40 text-on-surface-variant hover:text-on-surface hover:border-outline"
                }`}
              >
                <span
                  className={`w-1.5 h-1.5 rounded-full ${
                    isActive ? "bg-primary-fixed animate-ping" : "bg-outline"
                  }`}
                />
                <span>{s.tabLabel}</span>
              </button>
            );
          })}
        </div>

        {/* Diff Container Frame */}
        <div className="w-full border border-outline-variant/40 bg-surface-container-low relative shadow-2xl overflow-hidden">
          {/* Diff Header Metabar */}
          <div className="bg-surface-container px-4 md:px-space-md py-space-sm border-b border-outline-variant/30 flex flex-wrap justify-between items-center gap-space-sm">
            <div className="flex items-center gap-space-sm flex-wrap">
              <span className="font-label-meta text-[10px] md:text-label-meta text-primary-fixed bg-surface-container-highest px-space-xs py-0.5 uppercase tracking-wider font-semibold">
                {scenario.prNumber}
              </span>
              <span className="font-label-code text-xs md:text-label-code text-primary font-semibold break-all">
                {scenario.filePath}
              </span>
            </div>
            <div className="flex items-center gap-3 sm:gap-space-md font-label-code text-[10px] md:text-label-meta text-on-surface-variant flex-wrap">
              <span>{scenario.parser}</span>
              <span>{scenario.diffSummary}</span>
            </div>
          </div>

          {/* Diff Split Stream */}
          <div className="p-0 font-label-code text-xs md:text-label-code overflow-x-auto scrollbar-none w-full">
            <div className="min-w-[560px]">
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
                        : "bg-surface-container-lowest/40 hover:bg-surface-container/20"
                    }`}
                  >
                    <span
                      className={`w-10 sm:w-12 py-1 px-2 text-right select-none border-r border-outline-variant/20 shrink-0 ${
                        isDel
                          ? "text-error bg-error-container/30"
                          : "text-outline-variant bg-surface-container-low/50"
                      }`}
                    >
                      {line.oldLine ?? ""}
                    </span>
                    <span
                      className={`w-10 sm:w-12 py-1 px-2 text-right select-none border-r border-outline-variant/20 shrink-0 ${
                        isAdd
                          ? "text-primary-fixed bg-primary-fixed/10"
                          : "text-outline-variant bg-surface-container-low/50"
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
                          : "text-outline-variant"
                      }`}
                    >
                      {line.sign ?? " "}
                    </span>
                    <span
                      className={`py-1 px-space-sm whitespace-nowrap ${
                        isDel
                          ? "text-error line-through"
                          : isAdd
                          ? "text-primary"
                          : "text-secondary-fixed"
                      }`}
                    >
                      {line.content}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Floating Algorithmic Reviewer Injection */}
          <div className="m-space-xs sm:m-space-md border border-primary-fixed bg-surface-container-highest p-space-sm sm:p-space-md relative shadow-2xl">
            <div className="flex flex-wrap items-center justify-between pb-space-xs border-b border-outline-variant/40 mb-space-sm gap-2">
              <div className="flex items-center gap-space-sm flex-wrap">
                <span className="bg-primary-fixed text-on-primary-fixed font-label-meta px-1.5 py-0.5 font-bold uppercase tracking-wider text-[10px]">
                  KODEKS CRITIQUE
                </span>
                <span className="font-label-meta text-[11px] md:text-label-meta text-primary uppercase tracking-wider font-semibold">
                  {scenario.title}
                </span>
              </div>
              <span className="font-label-code text-[11px] text-primary-fixed font-bold shrink-0">
                {scenario.confidence}
              </span>
            </div>
            <div className="grid grid-cols-1 lg:grid-cols-12 gap-space-md">
              <div className="lg:col-span-8 flex flex-col gap-space-xs">
                <p className="font-body-md text-sm md:text-body-md text-primary font-medium">
                  {scenario.bodyMain}
                </p>
                <p className="font-body-md text-sm md:text-body-md text-secondary-fixed font-light leading-relaxed">
                  {scenario.bodySecondary}
                </p>
              </div>

              {/* Call Hierarchy Trace */}
              <div className="lg:col-span-4 bg-surface-container-lowest p-space-sm border border-outline-variant/30 flex flex-col justify-between gap-space-xs">
                <span className="font-label-meta text-[10px] text-outline uppercase tracking-wider mb-space-xs">
                  HIERARCHY TRACE
                </span>
                <div className="font-label-code text-[11px] flex flex-col gap-1 text-secondary-fixed">
                  {scenario.traceLines.map((trace, i) => (
                    <span
                      key={i}
                      className={`truncate ${
                        trace.isError
                          ? "text-error font-bold"
                          : trace.isPrimary
                          ? "text-primary"
                          : ""
                      }`}
                    >
                      {trace.text}
                    </span>
                  ))}
                </div>
                <div className="pt-space-xs border-t border-outline-variant/20 mt-space-xs flex justify-between font-label-meta text-[9px] text-primary-fixed font-semibold">
                  {scenario.badges.map((b, i) => (
                    <span key={i}>{b}</span>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
