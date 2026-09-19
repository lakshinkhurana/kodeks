import { LandingPageClient } from "@/components/LandingPageClient";
import { ProblemSection } from "@/components/ProblemSection";
import { MethodologySection } from "@/components/MethodologySection";
import { ReviewSection } from "@/components/ReviewSection";
import { ManifestoSection } from "@/components/ManifestoSection";

export default function HomePage() {
  return (
    <LandingPageClient>
      {/* Section 2: Cognitive Asymmetry / The Problem */}
      <ProblemSection />

      {/* Section 3: Dialectical Pipeline / Methodology Triptych */}
      <MethodologySection />

      {/* Section 4: Surgical PR Specification */}
      <ReviewSection />

      {/* Section 5: Philosophical Requisite / Manifesto */}
      <ManifestoSection />
    </LandingPageClient>
  );
}
