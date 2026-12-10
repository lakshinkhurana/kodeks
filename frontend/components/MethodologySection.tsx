import type { FC } from "react";

const steps = [
  { title: "Read the change", description: "When a pull request opens or gets a new commit, Kodeks fetches the diff and looks up related Python code when indexed context is available." },
  { title: "Review with context", description: "The AI reviewer examines the change alongside the available caller and dependency information." },
  { title: "Post the findings", description: "Kodeks checks that inline comments point to added lines and puts cross-file findings in the GitHub review summary." },
];

export const MethodologySection: FC = () => (
  <section
    id="pipeline"
    aria-labelledby="pipeline-heading"
    className="relative w-full py-space-xl md:py-space-2xl px-4 sm:px-6 md:px-8 lg:px-gutter-desktop z-10 border-b border-outline-variant/30"
  >
    <div className="max-w-5xl mx-auto w-full">
      <h2 id="pipeline-heading" className="font-headline-lg text-3xl md:text-4xl font-bold text-primary tracking-tight mb-space-lg">
        How it works
      </h2>
      <ol className="grid grid-cols-1 md:grid-cols-3 gap-4 md:gap-6">
        {steps.map(({ title, description }, index) => (
          <li key={title} className="p-5 md:p-6 bg-surface-container-low/60 border border-outline-variant/60">
            <span aria-hidden="true" className="text-primary-fixed font-label-code text-sm">0{index + 1}</span>
            <h3 className="font-headline-md text-lg text-primary font-bold my-2">{title}</h3>
            <p className="text-base text-secondary-fixed leading-relaxed">{description}</p>
          </li>
        ))}
      </ol>
    </div>
  </section>
);
