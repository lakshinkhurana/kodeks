"use client";

import type { FC } from "react";
import { GITHUB_REPO_URL } from "@/lib/constants";

interface SystemHeaderProps {
  frame: string;
  clock: string;
  onOpenSpec?: () => void;
}

export const SystemHeader: FC<SystemHeaderProps> = ({ frame, clock, onOpenSpec }) => {
  return (
    <header className="fixed top-0 left-0 w-full pointer-events-none z-50 transition-all duration-300 backdrop-blur-md bg-background/70 border-b border-outline-variant/30 pt-[env(safe-area-inset-top,0px)]">
      <div className="min-h-16 py-2 w-full px-4 sm:px-6 md:px-8 lg:px-gutter-desktop flex items-center justify-between gap-2 md:gap-4 pointer-events-auto">
        {/* Left Telemetry */}
        <div className="flex items-center gap-space-sm min-w-0">
          <span className="w-1.5 h-1.5 bg-primary-fixed inline-block shrink-0 animate-pulse shadow-[0_0_6px_#d4ff00]" />
          <div className="flex flex-col min-w-0">
            <span className="font-label-meta text-[10px] md:text-label-meta text-on-surface-variant uppercase tracking-widest flex items-center gap-1.5 truncate">
              SCROLL TO DIVE IN
            </span>
            <span className="font-label-meta text-[9px] md:text-[11px] text-secondary-container tracking-tight truncate">
              COORD: [37.7749° N, 122.4194° W] //{" "}
              <span className="text-primary-fixed" id="telemetry-frame">
                {frame || "FRAME_01"}
              </span>
            </span>
          </div>
        </div>

        {/* Right Status & Controls */}
        <div className="flex items-center gap-2 sm:gap-space-md shrink-0">
          <div className="flex items-center gap-space-xs">
            <span className="w-2 h-2 rounded-full bg-primary-fixed animate-ping" />
            <span className="font-label-meta text-[10px] md:text-label-meta text-on-surface uppercase tracking-widest hidden sm:inline">
              SYSTEM ONLINE
            </span>
            <span className="font-label-meta text-[10px] md:text-label-meta text-outline-variant hidden sm:inline">
              //
            </span>
            <span
              className="font-label-code text-[10px] md:text-label-meta text-on-surface-variant font-medium whitespace-nowrap"
              id="telemetry-clock"
            >
              {clock || "2026.09.16::00:00:00Z"}
            </span>
          </div>

          {onOpenSpec && (
            <button
              onClick={onOpenSpec}
              data-reticle="[SPEC // DOCS]"
              className="hidden lg:flex items-center gap-1 text-[11px] font-label-code text-secondary-fixed hover:text-primary-fixed px-2 py-1 rounded border border-outline-variant/40 hover:border-primary-fixed transition-colors"
            >
              <span>SPEC</span>
            </button>
          )}

          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            data-reticle="[REPO // GITHUB]"
            title="KODEKS GitHub Repository"
            className="w-8 h-8 rounded-full bg-primary flex items-center justify-center shrink-0 shadow-[0_0_12px_rgba(255,255,255,0.2)] hover:scale-105 transition-transform"
          >
            <span className="material-symbols-outlined text-on-primary text-[18px]">person</span>
          </a>
        </div>
      </div>

      <div className="w-full flex justify-between px-space-md pointer-events-none -mt-space-sm select-none">
        <span className="font-label-meta text-[10px] text-outline-variant">┌</span>
        <span className="font-label-meta text-[10px] text-outline-variant">┐</span>
      </div>
    </header>
  );
};
