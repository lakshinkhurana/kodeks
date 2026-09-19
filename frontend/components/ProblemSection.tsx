import type { FC } from "react";
import { AstGraphCanvas } from "@/components/AstGraphCanvas";

export const ProblemSection: FC = () => {
  return (
    <section
      id="problem"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 bg-surface-container-lowest/60 overflow-hidden"
    >
      <div className="max-w-5xl mx-auto flex flex-col gap-space-xl w-full">
        {/* Coordinate Header */}
        <div className="flex items-center justify-between border-b border-outline-variant/30 pb-space-xs">
          <span className="font-label-meta text-label-meta text-primary-fixed uppercase tracking-widest">
            [AXIS // 02 — COGNITIVE ASYMMETRY]
          </span>
          <span className="font-label-code text-[11px] md:text-label-code text-on-surface-variant">
            SYS_REF: BLIND_DIFF_PARADOX
          </span>
        </div>

        {/* Editorial Statement */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-space-lg items-start">
          <div className="lg:col-span-8">
            <h2 className="font-headline-lg text-2xl sm:text-3xl md:text-4xl lg:text-headline-lg font-bold text-primary tracking-tight leading-tight uppercase">
              CODE REVIEW IS BLIND WITHOUT CONTEXT.
            </h2>
          </div>
          <div className="lg:col-span-4 flex flex-col gap-space-sm pt-space-xs">
            <div className="w-8 h-[2px] bg-primary-fixed" />
            <p className="font-body-md text-body-md text-secondary-fixed font-light leading-relaxed">
              Traditional review systems inspect the isolated delta string. Kodeks first constructs an active semantic topology of your entire repository, evaluating mutations against cross-package invariants, dynamic lifecycles, and architectural intent.
            </p>
            <div className="font-label-code text-label-code text-outline tracking-wider pt-space-xs">
              // UNKNOWN CALLER DEGRADATION: 78.4%
            </div>
          </div>
        </div>

        {/* Interactive AST / Dependency Graph Engine Container */}
        <div className="w-full bg-surface-container-low/90 border border-outline-variant/40 p-space-sm sm:p-space-md md:p-space-lg relative overflow-hidden group shadow-2xl">
          <div className="flex flex-wrap justify-between items-center mb-space-md gap-2">
            <div className="flex items-center gap-space-xs">
              <span className="w-1.5 h-1.5 bg-primary-fixed animate-ping" />
              <span className="font-label-meta text-[11px] md:text-label-meta text-primary-fixed uppercase tracking-wider font-semibold">
                LIVE AST VECTOR SYNTHESIS
              </span>
            </div>
            <span className="font-label-code text-[11px] md:text-label-code text-on-surface-variant">
              GRAPH_SCALE: 1:1 RESOLUTION
            </span>
          </div>

          <AstGraphCanvas />
        </div>
      </div>
    </section>
  );
};
