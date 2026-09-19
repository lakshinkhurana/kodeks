"use client";

import { useEffect, type FC } from "react";
import { APP_NAME, GITHUB_APP_INSTALL_URL } from "@/lib/constants";

interface SpecificationModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export const SpecificationModal: FC<SpecificationModalProps> = ({ isOpen, onClose }) => {
  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") onClose();
    }
    if (isOpen) {
      window.addEventListener("keydown", onKeyDown);
      document.body.style.overflow = "hidden";
    }
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = "unset";
    };
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-4 sm:p-6 md:p-10 bg-black/80 backdrop-blur-md">
      <div className="relative w-full max-w-4xl max-h-[90vh] bg-surface-container-lowest border border-outline-variant/60 shadow-2xl flex flex-col overflow-hidden">
        {/* Modal Header */}
        <div className="bg-surface-container px-4 py-3 border-b border-outline-variant/40 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <span className="w-2 h-2 bg-primary-fixed shadow-[0_0_8px_#d4ff00]" />
            <span className="font-label-meta text-xs text-primary uppercase tracking-wider font-semibold">
              {APP_NAME} SPECIFICATION // SYSTEM ARCHITECTURE & SOT
            </span>
          </div>
          <button
            onClick={onClose}
            className="text-on-surface-variant hover:text-primary transition-colors font-label-code text-xs px-2 py-1 border border-outline-variant/40 hover:border-primary"
            data-reticle="[ACTION // CLOSE]"
          >
            [ESC // CLOSE]
          </button>
        </div>

        {/* Modal Scrollable Body */}
        <div className="p-6 md:p-8 overflow-y-auto space-y-6 font-body-md text-sm text-secondary-fixed">
          {/* Section 1: Overview */}
          <div>
            <span className="font-label-meta text-[10px] text-primary-fixed uppercase tracking-widest block mb-1">
              [OVERVIEW]
            </span>
            <h3 className="font-headline-md text-xl font-bold text-primary mb-2">
              Reconstructive AST & SOT Pipeline
            </h3>
            <p className="leading-relaxed">
              Standard LLM code reviewers evaluate diffs in isolation. When a pull request calls a method defined elsewhere in the repo, diff-only models hallucinate contracts, miss signature changes, or fail to observe async/sync mismatches. {APP_NAME} indexes repository ASTs into a bounded Source of Truth (SOT) call-graph, querying upstream callers and downstream callees before generating reviews.
            </p>
          </div>

          {/* Section 2: Verified Capabilities */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-4 border-t border-outline-variant/30">
            <div className="p-4 bg-surface-container-low border border-outline-variant/30">
              <span className="font-label-meta text-[9px] text-primary-fixed uppercase tracking-wider">
                CAPABILITY 01
              </span>
              <h4 className="font-headline-md text-base font-bold text-primary mt-1 mb-2">
                Cross-File Contract Resolution
              </h4>
              <p className="text-xs text-secondary-fixed leading-relaxed">
                Extracts callee method signatures, async flags (<code className="font-label-code text-primary-fixed">is_async=False</code>), and parameter bounds from base-branch projections. Catches runtime TypeErrors before code reaches staging.
              </p>
            </div>

            <div className="p-4 bg-surface-container-low border border-outline-variant/30">
              <span className="font-label-meta text-[9px] text-primary-fixed uppercase tracking-wider">
                CAPABILITY 02
              </span>
              <h4 className="font-headline-md text-base font-bold text-primary mt-1 mb-2">
                Dual-Channel Delivery & Zero-Hallucination
              </h4>
              <p className="text-xs text-secondary-fixed leading-relaxed">
                Review findings are strictly verified against unified diff line additions. Inline comments are placed only on modified lines. Unbound architectural alerts are cleanly partitioned into top-level PR body summaries.
              </p>
            </div>
          </div>

          {/* Section 3: Live Verification Scorecard */}
          <div className="p-4 bg-surface-container border border-outline-variant/40">
            <span className="font-label-meta text-[9px] text-primary-fixed uppercase tracking-wider block mb-2">
              VERIFICATION BENCHMARKS (TEST REPORT 2026)
            </span>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 text-center">
              <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
                <div className="font-display-xl text-2xl font-bold text-primary-fixed">92%</div>
                <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                  Review Accuracy
                </div>
              </div>
              <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
                <div className="font-display-xl text-2xl font-bold text-primary">0.0%</div>
                <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                  Line Hallucinations
                </div>
              </div>
              <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
                <div className="font-display-xl text-2xl font-bold text-primary">0%</div>
                <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                  Pipeline Crashes
                </div>
              </div>
              <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
                <div className="font-display-xl text-2xl font-bold text-primary-fixed">&lt;2s</div>
                <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                  Webhook Ingest
                </div>
              </div>
            </div>
          </div>

          {/* Section 4: PR Lifecycle */}
          <div className="space-y-2">
            <span className="font-label-meta text-[10px] text-primary-fixed uppercase tracking-widest block">
              [LIFECYCLE HOOKS]
            </span>
            <div className="font-label-code text-xs bg-surface-container-lowest p-3 border border-outline-variant/30 space-y-1">
              <div>→ <span className="text-primary font-bold">pull_request.opened</span>: Enqueues base SOT projection, fetches diff, performs cross-graph review.</div>
              <div>→ <span className="text-primary font-bold">pull_request.synchronize</span>: Evaluates updated commit, drops resolved findings, flags new diff deltas.</div>
              <div>→ <span className="text-primary-fixed font-bold">APPROVAL TRANSITION</span>: Issues official GitHub APPROVE when clean commit is verified.</div>
            </div>
          </div>
        </div>

        {/* Modal Footer */}
        <div className="bg-surface-container px-6 py-3 border-t border-outline-variant/30 flex flex-wrap items-center justify-between gap-4">
          <span className="font-label-code text-xs text-on-surface-variant">
            SOT ENGINE: AST SYMBOLIC PARSING // DUAL-CHANNEL PR REVIEWS
          </span>
          <a
            href={GITHUB_APP_INSTALL_URL}
            target="_blank"
            rel="noopener noreferrer"
            data-reticle="[CONNECT // GITHUB]"
            className="min-h-[40px] px-5 bg-primary-fixed text-black font-label-code text-xs font-bold uppercase tracking-wider flex items-center gap-2 hover:bg-white transition-colors"
          >
            <span>INSTALL GITHUB APP</span>
            <span className="material-symbols-outlined text-[16px]">arrow_forward</span>
          </a>
        </div>
      </div>
    </div>
  );
};
