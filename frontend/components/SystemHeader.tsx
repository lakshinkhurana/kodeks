"use client";

import { useRef, type FC } from "react";
import { GitFork } from "lucide-react";
import { APP_NAME, DASHBOARD_URL, GITHUB_APP_INSTALL_URL, GITHUB_REPO_URL } from "@/lib/constants";

const sections = [
  ["#problem", "Context"],
  ["#pipeline", "How it works"],
  ["#review", "Review example"],
  ["#manifesto", "Manifesto"],
];

interface SystemHeaderProps {
  onOpenSpec?: () => void;
}

export const SystemHeader: FC<SystemHeaderProps> = ({ onOpenSpec }) => {
  const menu = useRef<HTMLDetailsElement>(null);
  const navItem = "flex min-h-11 items-center whitespace-nowrap rounded px-3 text-sm text-secondary-fixed transition-colors hover:bg-surface-container hover:text-primary-fixed";
  const installLinkStyle = "min-h-11 items-center whitespace-nowrap rounded bg-primary-fixed px-3 text-sm font-semibold text-on-primary-fixed transition-colors hover:bg-primary";
  const signInLinkStyle = "inline-flex min-h-11 items-center whitespace-nowrap rounded border border-secondary-fixed bg-surface-container-low px-2 text-xs font-semibold text-primary transition-colors hover:border-primary-fixed hover:bg-surface-container hover:text-primary-fixed sm:px-3 sm:text-sm";
  const navigation = (
    <>
      {sections.map(([href, label]) => (
        <a key={href} href={href} className={navItem} onClick={() => menu.current?.removeAttribute("open")}>
          {label}
        </a>
      ))}
      {onOpenSpec && (
        <button type="button" className={navItem} onClick={(event) => {
          event.currentTarget.focus({ preventScroll: true });
          onOpenSpec();
        }}>Spec</button>
      )}
    </>
  );

  return (
    <header className="sticky top-0 z-50 border-b border-outline-variant bg-background/95 pt-[env(safe-area-inset-top,0px)]">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-1.5 px-2 sm:gap-2 sm:px-6 lg:px-gutter-desktop">
        <a href="#hero" aria-label="Kodeks home" className="inline-flex min-h-11 shrink-0 items-center gap-1.5 font-headline-md text-base font-bold tracking-wide text-primary sm:gap-2">
          <span aria-hidden="true" className="size-1.5 bg-primary-fixed" />
          {APP_NAME}
        </a>

        <nav aria-label="Main navigation" className="hidden items-center xl:flex">
          {navigation}
        </nav>

        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
          <a
            href={GITHUB_REPO_URL}
            target="_blank"
            rel="noopener noreferrer"
            aria-label="Kodeks GitHub repository"
            className="hidden size-11 items-center justify-center rounded text-secondary-fixed transition-colors hover:bg-surface-container hover:text-primary-fixed xl:inline-flex"
          >
            <GitFork size={18} aria-hidden="true" />
          </a>
          <a href={DASHBOARD_URL} className={signInLinkStyle}>
            Sign in with GitHub
          </a>
          <a
            href={GITHUB_APP_INSTALL_URL}
            target="_blank"
            rel="noopener noreferrer"
            className={`${installLinkStyle} hidden sm:inline-flex`}
          >
            Install GitHub App
          </a>

          <details
            ref={menu}
            className="xl:hidden"
            onKeyDown={(event) => {
              if (event.key === "Escape" && event.currentTarget.open) {
                event.currentTarget.open = false;
                event.currentTarget.querySelector("summary")?.focus();
              }
            }}
          >
            <summary className="flex min-h-11 cursor-pointer list-none items-center rounded px-1.5 text-xs font-medium text-secondary-fixed sm:px-2 sm:text-sm [&::-webkit-details-marker]:hidden">
              Menu
            </summary>
            <nav aria-label="Mobile navigation" className="absolute inset-x-0 top-full grid max-h-[calc(100dvh-4rem)] overflow-y-auto border-b border-outline-variant bg-background p-3 shadow-xl">
              {navigation}
              <a href={GITHUB_APP_INSTALL_URL} target="_blank" rel="noopener noreferrer" className={`${installLinkStyle} inline-flex sm:hidden`}>
                Install GitHub App
              </a>
              <a href={GITHUB_REPO_URL} target="_blank" rel="noopener noreferrer" className={`${navItem} gap-2`}>
                <GitFork size={16} aria-hidden="true" />
                GitHub repository
              </a>
            </nav>
          </details>
        </div>
      </div>
    </header>
  );
};
