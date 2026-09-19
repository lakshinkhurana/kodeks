"use client";

import type { FC } from "react";
import { APP_NAME, APP_VERSION, GITHUB_APP_INSTALL_URL } from "@/lib/constants";

interface SystemFooterProps {
  onOpenSpec?: (section?: string) => void;
}

export const SystemFooter: FC<SystemFooterProps> = ({ onOpenSpec }) => {
  return (
    <footer className="fixed bottom-0 left-0 w-full pointer-events-none z-50 transition-all duration-300 backdrop-blur-md bg-background/70 border-t border-outline-variant/30 pb-[env(safe-area-inset-bottom,0px)]">
      <div className="w-full flex justify-between px-space-md pointer-events-none -mb-space-sm select-none">
        <span className="font-label-meta text-[10px] text-outline-variant">└</span>
        <span className="font-label-meta text-[10px] text-outline-variant">┘</span>
      </div>

      <div className="min-h-14 py-3 md:py-3 lg:py-0 lg:h-16 w-full px-4 sm:px-6 md:px-8 lg:px-gutter-desktop flex flex-col md:flex-row md:flex-wrap lg:flex-nowrap items-center justify-between pointer-events-auto gap-2.5 md:gap-2 lg:gap-space-md">
        {/* Brand & Tagline */}
        <div className="flex items-center justify-between w-full md:w-auto gap-2 sm:gap-space-md">
          <div className="flex items-center gap-2">
            <span className="font-headline-md text-label-code font-bold tracking-wider text-primary">
              {APP_NAME}
            </span>
            <span className="font-label-meta text-outline-variant">/</span>
            <span className="font-label-meta text-[9px] sm:text-[10px] md:text-label-meta text-on-surface-variant uppercase tracking-widest truncate">
              AI CODE REVIEW // STRICT DIALECTIC
            </span>
          </div>
          <span className="font-label-meta text-[9px] text-primary-fixed uppercase tracking-wider hidden md:inline lg:hidden">
            {APP_VERSION}
          </span>
        </div>

        {/* Navigation Links */}
        <div className="flex items-center justify-center gap-3 sm:gap-space-md w-full md:w-auto">
          <nav className="flex items-center gap-4 sm:gap-space-md">
            <a
              href="#manifesto"
              data-reticle="[VIEW // MANIFESTO]"
              className="interactive-link uppercase tracking-widest transition-colors text-primary-container font-semibold font-label-meta text-[11px] md:text-label-meta py-1 px-1.5"
            >
              Manifesto
            </a>
            <a
              href="#problem"
              data-reticle="[VIEW // ARCH]"
              className="interactive-link font-label-meta text-[11px] md:text-label-meta uppercase tracking-widest text-on-surface-variant hover:text-on-surface transition-colors py-1 px-1.5"
            >
              Architecture
            </a>
            <a
              href="#pipeline"
              data-reticle="[VIEW // PIPELINE]"
              className="interactive-link font-label-meta text-[11px] md:text-label-meta uppercase tracking-widest text-on-surface-variant hover:text-on-surface transition-colors py-1 px-1.5"
            >
              Pipeline
            </a>
            <a
              href="#review"
              data-reticle="[VIEW // REVIEW]"
              className="interactive-link font-label-meta text-[11px] md:text-label-meta uppercase tracking-widest text-on-surface-variant hover:text-on-surface transition-colors py-1 px-1.5"
            >
              Review
            </a>
            {onOpenSpec && (
              <button
                onClick={() => onOpenSpec("specification")}
                data-reticle="[VIEW // SPEC]"
                className="interactive-link font-label-meta text-[11px] md:text-label-meta uppercase tracking-widest text-on-surface-variant hover:text-primary-fixed transition-colors py-1 px-1.5"
              >
                Spec
              </button>
            )}
          </nav>
        </div>

        {/* Quick Sync Button */}
        <div className="flex items-center justify-center md:justify-end w-full md:w-auto pt-2 md:pt-0 border-t border-outline-variant/20 md:border-t-0">
          <a
            href={GITHUB_APP_INSTALL_URL}
            target="_blank"
            rel="noopener noreferrer"
            data-reticle="[SYNC // GITHUB]"
            className="interactive-link font-label-code text-xs md:text-label-code text-on-surface uppercase tracking-widest hover:text-primary-container flex items-center gap-space-xs transition-colors py-1 px-2 shrink-0 group"
          >
            <span className="font-label-meta text-[10px] text-secondary-container">SYNC</span>
            <span className="whitespace-nowrap">GITHUB → {APP_NAME}</span>
            <span className="material-symbols-outlined text-[14px] group-hover:translate-x-1 transition-transform">
              arrow_forward
            </span>
          </a>
        </div>
      </div>
    </footer>
  );
};
