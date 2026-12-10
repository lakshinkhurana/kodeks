"use client";

import {useEffect,useRef,type FC} from "react";
import { APP_NAME, GITHUB_APP_INSTALL_URL } from "@/lib/constants";

interface SpecificationModalProps {
  isOpen: boolean;
  onClose: () => void;
}

export const SpecificationModal: FC<SpecificationModalProps> = ({ isOpen, onClose }) => {
  const dialogRef=useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const dialog=dialogRef.current;
    if (!isOpen || !dialog) return;
    const rootStyle=document.documentElement.style;
    const previousOverflow=rootStyle.overflow;
    dialog.showModal();
    rootStyle.overflow="hidden";
    return () => {
      rootStyle.overflow=previousOverflow;
      dialog.close();
    };
  },[isOpen]);

  return (
    <dialog
      ref={dialogRef}
      aria-labelledby="specification-title"
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      className="fixed inset-0 m-auto max-w-4xl w-[calc(100%-2rem)] max-h-[90dvh] bg-surface-container-lowest border border-outline-variant/60 shadow-2xl open:flex flex-col overflow-hidden backdrop:bg-black/80 backdrop:backdrop-blur-md"
    >
      <div className="bg-surface-container px-4 py-2 border-b border-outline-variant/40 flex shrink-0 items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <span className="w-2 h-2 shrink-0 bg-primary-fixed shadow-[0_0_8px_#d4ff00]" aria-hidden="true" />
          <h2 id="specification-title" className="font-label-meta text-xs text-primary uppercase tracking-wider font-semibold">
            {APP_NAME} specification
          </h2>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="shrink-0 whitespace-nowrap min-h-11 px-3 text-on-surface-variant hover:text-primary transition-colors font-label-code text-sm border border-outline-variant/40 hover:border-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary-fixed"
        >
          Close
        </button>
      </div>

      <div className="min-h-0 p-4 sm:p-6 md:p-8 overflow-y-auto overscroll-contain space-y-6 font-body-md text-sm text-secondary-fixed">
        <div>
          <h3 className="font-headline-md text-xl font-bold text-primary mb-2">
            Repository context
          </h3>
          <p className="leading-relaxed">
            {APP_NAME} indexes Python code into a call graph using the repository's abstract syntax trees (ASTs). The reviewer can use this graph to check how a pull request affects callers or functions outside the changed files.
          </p>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 pt-4 border-t border-outline-variant/30">
          <div className="p-4 bg-surface-container-low border border-outline-variant/30">
            <h3 className="font-headline-md text-base font-bold text-primary mb-2">
              Cross-file contract changes
            </h3>
            <p className="text-xs text-secondary-fixed leading-relaxed">
              Function signatures and async flags help surface mismatches, such as awaiting a synchronous function.
            </p>
          </div>

          <div className="p-4 bg-surface-container-low border border-outline-variant/30">
            <h3 className="font-headline-md text-base font-bold text-primary mb-2">
              Inline comments and summaries
            </h3>
            <p className="text-xs text-secondary-fixed leading-relaxed">
              Inline comments are checked against lines added in the diff. Findings about unchanged code go in the pull request review summary.
            </p>
          </div>
        </div>

        <div className="p-4 bg-surface-container border border-outline-variant/40">
          <h3 className="font-headline-md text-base font-bold text-primary mb-2">Test results</h3>
          <p className="mb-3 text-sm">
            The 2026 test report covers five pull requests and eight automated reviews.{" "}
            <a
              href="https://github.com/lakshinkhurana/kodeks/blob/main/docs/KODEKS_TEST_REPORT.md#final-verification-summary"
              className="text-primary-fixed underline underline-offset-2"
            >
              Read the test report
            </a>
          </p>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 sm:gap-4 text-center">
            <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
              <div className="font-display-xl text-2xl font-bold text-primary-fixed">92%</div>
              <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                Reported review accuracy
              </div>
            </div>
            <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
              <div className="font-display-xl text-2xl font-bold text-primary">0</div>
              <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                Invalid inline placements
              </div>
            </div>
            <div className="p-3 bg-surface-container-lowest border border-outline-variant/30">
              <div className="font-display-xl text-2xl font-bold text-primary">0</div>
              <div className="font-label-meta text-[9px] text-on-surface-variant uppercase mt-1">
                Pipeline crashes
              </div>
            </div>
          </div>
        </div>

        <div className="space-y-2">
          <h3 className="font-headline-md text-base font-bold text-primary">Pull request lifecycle</h3>
          <ul className="text-sm list-disc pl-5 space-y-1">
            <li>Opening a pull request starts a review of the diff.</li>
            <li>Pushing a commit to an open pull request starts a new review.</li>
            <li>GitHub receives an approval when the review has no findings.</li>
          </ul>
        </div>
      </div>

      <div className="bg-surface-container px-4 sm:px-6 py-3 border-t border-outline-variant/30 flex shrink-0 justify-end">
        <a
          href={GITHUB_APP_INSTALL_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="min-h-11 px-5 bg-primary-fixed text-black font-label-code text-xs font-bold uppercase tracking-wider flex items-center gap-2 hover:bg-white transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-fixed"
        >
          Install GitHub App
        </a>
      </div>
    </dialog>
  );
};
