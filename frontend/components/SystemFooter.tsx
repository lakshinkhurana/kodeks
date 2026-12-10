"use client";

import type { FC } from "react";
import { APP_NAME, GITHUB_REPO_URL } from "@/lib/constants";

interface SystemFooterProps {
  onOpenSpec?: () => void;
}

export const SystemFooter: FC<SystemFooterProps> = ({ onOpenSpec }) => (
  <footer className="relative z-10 border-t border-outline-variant bg-surface-container-lowest pb-[env(safe-area-inset-bottom,0px)]">
    <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-5 sm:px-6">
      <span className="font-headline-md font-bold tracking-wider text-primary">{APP_NAME}</span>
      <nav aria-label="Footer" className="flex flex-wrap items-center gap-x-5 text-sm text-secondary-fixed">
        <a href={GITHUB_REPO_URL} target="_blank" rel="noopener noreferrer" className="py-2 transition-colors hover:text-primary-fixed">GitHub repository</a>
        {onOpenSpec && (
          <button type="button" onClick={(event) => {
            event.currentTarget.focus({ preventScroll: true });
            onOpenSpec();
          }} className="py-2 transition-colors hover:text-primary-fixed">Spec</button>
        )}
        <a href="#hero" className="py-2 transition-colors hover:text-primary-fixed">Back to top</a>
      </nav>
    </div>
  </footer>
);
