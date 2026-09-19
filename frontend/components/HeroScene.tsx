"use client";

import type { FC } from "react";

export interface HeroSceneProps {
  dialecticIndex: string;
  depth: string;
  heroShift: {
    kodX: number;
    kodY: number;
    eksX: number;
    eksY: number;
  };
}

export const HeroScene: FC<HeroSceneProps> = ({
  dialecticIndex,
  depth,
  heroShift,
}) => {
  return (
    <section
      id="hero"
      className="relative w-full min-h-[100svh] lg:min-h-screen flex flex-col justify-between p-4 sm:p-6 lg:p-8 z-10 select-none border-b border-outline-variant/30 pb-[max(1rem,env(safe-area-inset-bottom))]"
    >
      {/* Spatial Top Axis */}
      <div className="w-full flex flex-wrap justify-between items-start pt-space-sm gap-2 sm:gap-4 z-20">
        <div className="flex flex-col min-w-0">
          <span className="font-label-meta text-label-meta text-primary-fixed uppercase tracking-widest">
            [PHASE // 00.1]
          </span>
          <span className="font-label-code text-[11px] md:text-label-code text-secondary-fixed-dim truncate">
            RECONSTRUCTIVE_ENGINEERING_INTERFACE
          </span>
        </div>
        <div className="text-right flex flex-col items-end min-w-0">
          <span
            className="font-label-meta text-label-meta text-on-surface-variant uppercase tracking-widest"
            id="telemetry-dialectic"
          >
            DIALECTIC_INDEX // {dialecticIndex}
          </span>
          <span
            className="font-label-code text-[11px] md:text-label-code text-secondary-fixed-dim"
            id="telemetry-depth"
          >
            {depth}
          </span>
        </div>
      </div>

      {/* Fluid Typography Canvas */}
      <div className="relative w-full my-auto flex flex-col justify-center py-4 md:py-6 overflow-hidden">
        {/* Upper Splinter 'KOD' */}
        <div className="w-full flex justify-center md:justify-start overflow-hidden px-2">
          <h1
            id="hero-kod"
            className="gpu-layer font-display-xl text-[clamp(3.5rem,16vw,6rem)] md:text-[clamp(4.5rem,14vw,9rem)] lg:text-[clamp(6rem,17vw,16rem)] font-extrabold tracking-tighter text-primary leading-none select-none opacity-95 transition-transform duration-300 ease-out hover:translate-x-2 drop-shadow-[0_10px_35px_rgba(0,0,0,0.8)] max-w-full"
            style={{
              transform: `translate3d(${heroShift.kodX}px, ${heroShift.kodY}px, 0)`,
            }}
          >
            KOD
          </h1>
        </div>

        {/* Center Editorial Manifesto Matrix */}
        <div className="w-full max-w-sm sm:max-w-md md:max-w-xl lg:max-w-2xl mx-auto py-3 md:py-space-md px-4 sm:px-6 md:px-gutter bg-surface-container-lowest/85 backdrop-blur-md border-l-2 border-primary-fixed my-2 sm:my-space-xs z-20 shadow-2xl transition-all duration-300 hover:border-l-4">
          <div className="flex items-center gap-space-xs mb-1 sm:mb-space-xs">
            <span className="w-2 h-2 bg-primary-fixed shadow-[0_0_8px_#d4ff00]" />
            <p className="font-label-meta text-[10px] sm:text-[11px] md:text-label-meta text-primary-fixed tracking-[0.2em] sm:tracking-[0.25em] uppercase font-semibold">
              KODE REVIEW, RECONSTRUCTED.
            </p>
          </div>
          <p className="font-body-md text-xs sm:text-sm md:text-body-lg text-secondary-fixed font-light leading-relaxed">
            A context-aware code review engine that understands your whole repository, not just your diff. Synthesizing holistic codebase topology before rendering algorithmic judgment.
          </p>
        </div>

        {/* Lower Splinter 'EKS' */}
        <div className="w-full flex justify-center md:justify-end overflow-hidden px-2">
          <h1
            id="hero-eks"
            className="gpu-layer font-display-xl text-[clamp(3.5rem,16vw,6rem)] md:text-[clamp(4.5rem,14vw,9rem)] lg:text-[clamp(6rem,17vw,16rem)] font-extrabold tracking-tighter text-outline leading-none select-none opacity-40 transition-transform duration-300 ease-out hover:-translate-x-2 max-w-full"
            style={{
              transform: `translate3d(${heroShift.eksX}px, ${heroShift.eksY}px, 0)`,
            }}
          >
            EKS
          </h1>
        </div>
      </div>

      {/* Section Foot Coordinate & Scroll Indication */}
      <div className="w-full flex flex-col sm:flex-row justify-between sm:items-end pb-space-sm pt-space-md border-t border-outline-variant/30 gap-space-xs z-20">
        <div className="flex items-center gap-space-sm">
          <span className="material-symbols-outlined text-primary-fixed text-[18px] animate-bounce">
            arrow_downward
          </span>
          <span className="font-label-meta text-[10px] md:text-label-meta text-on-surface-variant uppercase tracking-widest">
            INITIALIZE CONTINUOUS AUDIT DESCENT
          </span>
        </div>
        <div className="font-label-code text-[11px] md:text-label-code text-secondary-fixed-dim">
          MEM: 44.8GB // REPO_NODES: 819,204
        </div>
      </div>
    </section>
  );
};
