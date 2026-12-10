import type { FC } from "react";
import { AstGraphCanvas } from "@/components/AstGraphCanvas";

export const ProblemSection: FC = () => {
  return (
    <section
      id="problem"
      aria-labelledby="context-heading"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 bg-surface-container-lowest/60"
    >
      <div className="max-w-5xl mx-auto flex flex-col gap-space-lg w-full">
        <h2 id="context-heading" className="font-headline-lg text-3xl md:text-4xl font-bold text-primary tracking-tight">
          Context
        </h2>
        <p className="max-w-2xl text-base text-secondary-fixed leading-relaxed">
          A change can break code outside the diff. Kodeks indexes Python source to find callers and dependencies that can help explain the impact of a pull request.
        </p>
        <div className="w-full bg-surface-container-low/90 border border-outline-variant/60 p-space-sm sm:p-space-md md:p-space-lg">
          <h3 className="mb-4 font-label-code text-sm text-primary-fixed font-semibold">Example Python dependency graph</h3>
          <AstGraphCanvas />
        </div>
      </div>
    </section>
  );
};
