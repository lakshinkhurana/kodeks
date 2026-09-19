"use client";

import type { FC } from "react";
import { GITHUB_APP_INSTALL_URL } from "@/lib/constants";

interface CTASectionProps {
  onOpenSpec?: () => void;
}

export const CTASection: FC<CTASectionProps> = ({ onOpenSpec }) => {
  return (
    <section
      id="deploy"
      className="relative w-full py-20 md:py-28 lg:py-36 px-4 md:px-8 z-10 bg-surface-container-lowest overflow-hidden"
    >
      <div className="max-w-4xl mx-auto flex flex-col items-center text-center gap-6 md:gap-space-lg w-full">
        <div className="flex items-center gap-space-xs">
          <span className="w-2 h-2 bg-primary-fixed shadow-[0_0_8px_#d4ff00]" />
          <span className="font-label-meta text-[10px] md:text-xs tracking-widest text-primary-fixed uppercase font-semibold">
            ■ DEPLOY SYSTEM PROTOCOL
          </span>
        </div>

        <h3 className="font-headline-lg text-2xl sm:text-3xl md:text-4xl lg:text-headline-lg font-bold text-primary uppercase tracking-tight max-w-xs sm:max-w-sm md:max-w-xl leading-tight">
          LET KODEKS REVIEW WHAT YOU SHIP.
        </h3>

        <p className="font-body-md text-xs md:text-sm text-neutral-400 max-w-md mx-auto font-light leading-relaxed mb-2 md:mb-4">
          Integrate directly into your organizational repositories. Instant architectural graph construction. Zero noisy false-positives.
        </p>

        {/* Buttons: side-by-side on md+, stacked on mobile */}
        <div className="flex flex-col sm:flex-row items-center gap-3.5 sm:gap-4 w-full justify-center max-w-xs sm:max-w-none mx-auto">
          <a
            href={GITHUB_APP_INSTALL_URL}
            target="_blank"
            rel="noopener noreferrer"
            id="cta-connect-btn"
            data-reticle="[SYNC // AUTH]"
            className="interactive-btn w-full sm:w-auto min-h-[48px] py-3.5 px-6 md:px-space-xl bg-[#D4FF00] text-black font-label-code text-xs md:text-label-code font-bold uppercase tracking-widest hover:bg-surface-container-lowest hover:text-primary-fixed border border-[#D4FF00] transition-all duration-200 flex items-center justify-center gap-space-sm group shadow-[0_0_20px_rgba(212,255,0,0.25)]"
          >
            <span>CONNECT GITHUB</span>
            <span className="material-symbols-outlined text-[18px] group-hover:translate-x-1 transition-transform">
              arrow_forward
            </span>
          </a>

          <button
            type="button"
            onClick={onOpenSpec}
            data-reticle="[VIEW // SPEC]"
            className="interactive-btn w-full sm:w-auto min-h-[48px] py-3.5 px-6 md:px-space-lg bg-transparent text-secondary-fixed font-label-code text-xs md:text-label-code uppercase tracking-widest border border-neutral-700 hover:border-primary hover:text-primary transition-all duration-200 flex items-center justify-center"
          >
            <span>READ THE SPECIFICATION</span>
          </button>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-2 sm:gap-space-sm md:gap-space-md pt-4 md:pt-space-md text-on-surface-variant font-label-meta text-[10px] md:text-label-meta uppercase tracking-wider text-center">
          <span>AI-POWERED CODE REVIEW</span>
          <span>//</span>
          <span>CONTEXT FIRST</span>
          <span>//</span>
          <span>STRICT VERIFICATION</span>
        </div>
      </div>
    </section>
  );
};
