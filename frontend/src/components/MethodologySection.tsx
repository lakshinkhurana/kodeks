import type { FC } from "react";

export const MethodologySection: FC = () => {
  return (
    <section
      id="pipeline"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 overflow-hidden"
    >
      <div className="max-w-5xl mx-auto flex flex-col gap-space-xl w-full">
        {/* Coordinate Header */}
        <div className="flex items-center justify-between border-b border-outline-variant/30 pb-space-xs">
          <span className="font-label-meta text-label-meta text-primary-fixed uppercase tracking-widest">
            [AXIS // 03 — DIALECTICAL PIPELINE]
          </span>
          <span className="font-label-code text-[11px] md:text-label-code text-on-surface-variant">
            TRI_PHASE_SYNTHESIS
          </span>
        </div>

        {/* Conceptual Stages Triptych */}
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6 lg:gap-8 w-full">
          {/* Stage 01: RECONSTRUCT */}
          <div className="flex flex-col p-6 md:p-8 bg-surface-container-low/30 border border-outline-variant/30 hover:bg-surface-container/30 transition-colors group w-full">
            <div className="flex justify-between items-baseline mb-space-lg">
              <span className="font-display-xl text-3xl md:text-headline-lg font-extrabold text-outline-variant group-hover:text-primary-fixed transition-colors">
                01
              </span>
              <span className="font-label-meta text-label-meta text-on-surface-variant tracking-widest uppercase">
                INGESTION
              </span>
            </div>
            <h3 className="font-headline-md text-xl md:text-headline-md text-primary font-bold uppercase mb-space-sm">
              RECONSTRUCT
            </h3>
            <p className="font-body-md text-body-md text-secondary-fixed font-light leading-relaxed mb-space-md">
              Build a structural understanding of the repository: functions, deep inheritance, dependencies, architectural constraints, and undocumented implicit state lifecycles.
            </p>
            <div className="mt-auto pt-space-md border-t border-outline-variant/20 font-label-code text-label-meta text-primary-fixed flex flex-wrap items-center justify-between gap-2 break-words">
              <span className="break-all">METHOD: SYMBOLIC_INDEX</span>
              <span className="shrink-0">O(log N)</span>
            </div>
          </div>

          {/* Stage 02: REVIEW */}
          <div className="flex flex-col p-6 md:p-8 bg-surface-container-low/40 border border-outline-variant/30 hover:bg-surface-container/40 transition-colors group w-full">
            <div className="flex justify-between items-baseline mb-space-lg">
              <span className="font-display-xl text-3xl md:text-headline-lg font-extrabold text-outline-variant group-hover:text-primary-fixed transition-colors">
                02
              </span>
              <span className="font-label-meta text-label-meta text-on-surface-variant tracking-widest uppercase">
                EVALUATION
              </span>
            </div>
            <h3 className="font-headline-md text-xl md:text-headline-md text-primary font-bold uppercase mb-space-sm">
              REVIEW
            </h3>
            <p className="font-body-md text-body-md text-secondary-fixed font-light leading-relaxed mb-space-md">
              Analyze the pull request not as isolated modifications, but as mutations impacting downstream consumer invariants across adjacent workspaces and packages.
            </p>
            <div className="mt-auto pt-space-md border-t border-outline-variant/20 font-label-code text-label-meta text-primary-fixed flex flex-wrap items-center justify-between gap-2 break-words">
              <span className="break-all">METHOD: CROSS_GRAPH_EVAL</span>
              <span className="shrink-0">POLY_HEURISTIC</span>
            </div>
          </div>

          {/* Stage 03: VERIFY (On tablet: spans 2 cols on row 2, 1 col on desktop) */}
          <div className="flex flex-col p-6 md:p-8 bg-surface-container-low/30 border border-outline-variant/30 hover:bg-surface-container/30 transition-colors group w-full md:col-span-2 lg:col-span-1">
            <div className="flex justify-between items-baseline mb-space-lg">
              <span className="font-display-xl text-3xl md:text-headline-lg font-extrabold text-outline-variant group-hover:text-primary-fixed transition-colors">
                03
              </span>
              <span className="font-label-meta text-label-meta text-on-surface-variant tracking-widest uppercase">
                CRITIQUE
              </span>
            </div>
            <h3 className="font-headline-md text-xl md:text-headline-md text-primary font-bold uppercase mb-space-sm">
              VERIFY
            </h3>
            <p className="font-body-md text-body-md text-secondary-fixed font-light leading-relaxed mb-space-md">
              Check findings against the surrounding code to systematically weed out hallucinatory, pedantic, or false recommendations before a human engineer ever reads them.
            </p>
            <div className="mt-auto pt-space-md border-t border-outline-variant/20 font-label-code text-label-meta text-primary-fixed flex flex-wrap items-center justify-between gap-2 break-words">
              <span className="break-all">METHOD: ZERO_NOISE_PRUNE</span>
              <span className="shrink-0">HIGH_PRECISION</span>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
