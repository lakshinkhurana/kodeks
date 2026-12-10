"use client";

import type { FC } from "react";
import { GITHUB_APP_INSTALL_URL } from "@/lib/constants";

interface CTASectionProps {
  onOpenSpec?: () => void;
}

export const CTASection: FC<CTASectionProps> = ({ onOpenSpec }) => (
  <section id="deploy" className="relative z-10 bg-surface-container-lowest px-4 py-16 sm:px-6 md:py-24">
    <div className="mx-auto flex max-w-2xl flex-col items-center gap-5 text-center">
      <h2 className="text-balance font-headline-lg text-2xl font-bold leading-tight tracking-tight text-primary sm:text-3xl md:text-4xl">
        Let Kodeks review your next pull request.
      </h2>
      <p className="max-w-md text-base leading-relaxed text-secondary-fixed">
        Choose which repositories Kodeks can review and get feedback directly in GitHub.
      </p>
      <div className="flex flex-wrap justify-center gap-3 pt-1">
        <a
          href={GITHUB_APP_INSTALL_URL}
          target="_blank"
          rel="noopener noreferrer"
          id="cta-connect-btn"
          className="inline-flex min-h-12 items-center rounded bg-primary-fixed px-5 text-sm font-semibold text-on-primary-fixed transition-colors hover:bg-primary"
        >
          Install GitHub App
        </a>
        {onOpenSpec && (
          <button
            type="button"
            onClick={(event) => {
              event.currentTarget.focus({ preventScroll: true });
              onOpenSpec();
            }}
            className="inline-flex min-h-12 items-center rounded border border-outline px-5 text-sm font-semibold text-primary transition-colors hover:border-primary-fixed hover:text-primary-fixed"
          >
            Read the specification
          </button>
        )}
      </div>
    </div>
  </section>
);
