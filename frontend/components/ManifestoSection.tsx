import type { FC } from "react";

export const ManifestoSection: FC = () => {
  return (
    <section
      id="manifesto"
      aria-labelledby="manifesto-heading"
      className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30 overflow-hidden"
    >
      <div className="max-w-5xl mx-auto flex flex-col items-start gap-space-lg w-full">
        <h2 id="manifesto-heading" className="font-headline-lg text-3xl md:text-4xl font-bold text-primary tracking-tight">
          Manifesto
        </h2>

        {/* Editorial Typography Manifesto */}
        <div className="w-full flex flex-col">
          <p className="font-headline-lg text-2xl sm:text-3xl md:text-[6vw] lg:text-[5vw] font-black text-primary uppercase tracking-tight md:tracking-tighter leading-[1.05] md:leading-[0.9] break-words">
            READ THE CODE.
          </p>
          <p className="font-headline-lg text-2xl sm:text-3xl md:text-[6vw] lg:text-[5vw] font-black text-secondary-fixed uppercase tracking-tight md:tracking-tighter leading-[1.05] md:leading-[0.9] break-words">
            UNDERSTAND THE CHANGE.
          </p>
        </div>

        <div className="w-full max-w-3xl pt-space-md border-t border-outline-variant/30">
          <p className="font-body-lg text-body-md md:text-body-lg text-secondary-fixed font-light leading-relaxed">
            Synthetic intelligence in software development failed when it was relegated to inline autocomplete and boilerplate regurgitation. True intelligence operates as a relentless, principled reviewer—one that holds your architectural contract in complete focus and refuses to validate structural decay.
          </p>
        </div>
      </div>
    </section>
  );
};
