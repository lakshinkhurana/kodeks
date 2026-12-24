import { DASHBOARD_URL, GITHUB_APP_INSTALL_URL } from "@/lib/constants";

const wordmark = "block select-none font-display-xl text-[clamp(3.5rem,16vw,6rem)] font-extrabold leading-none tracking-tighter md:text-[clamp(4.5rem,14vw,9rem)] lg:text-[clamp(6rem,17vw,16rem)]";

const secondaryAction = "inline-flex min-h-11 items-center rounded border border-outline px-3 text-xs font-semibold text-primary transition-colors hover:border-primary-fixed hover:text-primary-fixed sm:text-sm";
const signInAction = "inline-flex min-h-11 items-center whitespace-nowrap rounded border border-secondary-fixed bg-surface-container-low px-3 text-xs font-semibold text-primary transition-colors hover:border-primary-fixed hover:bg-surface-container hover:text-primary-fixed sm:text-sm";

export const HeroScene = () => (
  <section id="hero" className="relative z-10 flex min-h-[calc(100svh-4rem)] flex-col justify-center gap-3 border-b border-outline-variant/60 px-4 py-10 sm:px-6 lg:px-8">
    <span id="hero-kod" aria-hidden="true" className={`${wordmark} text-center text-primary md:text-left`}>KOD</span>

    <div className="z-10 mx-auto w-full max-w-2xl border-l-2 border-primary-fixed bg-surface-container-lowest/85 p-4 shadow-2xl backdrop-blur-md sm:px-6">
      <h1 className="flex items-center gap-2 font-label-meta text-xs font-semibold uppercase tracking-[0.2em] text-primary-fixed">
        <span aria-hidden="true" className="size-2 shrink-0 bg-primary-fixed shadow-[0_0_8px_#d4ff00]" />
        AI code review for GitHub pull requests
      </h1>
      <p className="mt-2 text-sm leading-relaxed text-secondary-fixed sm:text-base">
        Kodeks posts inline findings on GitHub diffs. It uses Python call graphs for repository context.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <a
          href={GITHUB_APP_INSTALL_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex min-h-11 items-center rounded bg-primary-fixed px-3 text-xs font-semibold text-on-primary-fixed transition-colors hover:bg-primary sm:text-sm"
        >
          Install GitHub App
        </a>
        <a href={DASHBOARD_URL} className={signInAction}>
          Sign in with GitHub
        </a>
        <a href="#review" className={secondaryAction}>
          See a review
        </a>
      </div>
    </div>

    <span id="hero-eks" aria-hidden="true" className={`${wordmark} text-center text-outline/60 md:text-right`}>EKS</span>
  </section>
);
