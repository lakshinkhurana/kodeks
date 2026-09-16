import { useState, type FC } from "react";
import { ShaderBackground } from "../components/ShaderBackground";
import { TechnicalReticle } from "../components/TechnicalReticle";
import { SystemHeader } from "../components/SystemHeader";
import { SystemFooter } from "../components/SystemFooter";
import { HeroScene } from "../components/HeroScene";
import { ProblemSection } from "../components/ProblemSection";
import { MethodologySection } from "../components/MethodologySection";
import { ReviewSection } from "../components/ReviewSection";
import { ManifestoSection } from "../components/ManifestoSection";
import { CTASection } from "../components/CTASection";
import { SpecificationModal } from "../components/SpecificationModal";
import { useScrollTelemetry } from "../hooks/useScrollTelemetry";
import { useMissionClock } from "../hooks/useMissionClock";

export const LandingPage: FC = () => {
  const [isSpecOpen, setIsSpecOpen] = useState(false);
  const telemetry = useScrollTelemetry();
  const clock = useMissionClock();

  return (
    <div className="bg-background font-body-md text-on-surface antialiased selection:bg-primary-container selection:text-on-primary-fixed min-h-screen relative overflow-x-hidden">
      {/* Live Procedural WebGL Shader Background */}
      <ShaderBackground />

      {/* Desktop Custom Technical Reticle */}
      <TechnicalReticle />

      {/* Ambient Micro-Grid Overlay */}
      <div
        className="fixed inset-0 pointer-events-none bg-[radial-gradient(#1f2533_1px,transparent_1px)] [background-size:32px_32px] opacity-20 z-0"
        aria-hidden="true"
      />

      {/* Blueprint Guides */}
      <div
        className="fixed inset-0 pointer-events-none border-x border-outline-variant/30 max-w-7xl mx-auto z-10"
        aria-hidden="true"
      />

      {/* Fixed Spatial Header */}
      <SystemHeader
        frame={telemetry.frame}
        clock={clock}
        onOpenSpec={() => setIsSpecOpen(true)}
      />

      {/* Main Scrollable Content Wrapper */}
      <main className="w-full pt-16 relative z-10 overflow-x-hidden" id="scroll-content">
        <div className="flex flex-col w-full relative">
          {/* Section 1: Hero / Opening View */}
          <HeroScene
            dialecticIndex={telemetry.dialecticIndex}
            depth={telemetry.depth}
            heroShift={telemetry.heroShift}
          />

          {/* Section 2: Cognitive Asymmetry / The Problem */}
          <ProblemSection />

          {/* Section 3: Dialectical Pipeline / Methodology Triptych */}
          <MethodologySection />

          {/* Section 4: Surgical PR Specification */}
          <ReviewSection />

          {/* Section 5: Philosophical Requisite / Manifesto */}
          <ManifestoSection />

          {/* Section 6: Closing CTA Section */}
          <CTASection onOpenSpec={() => setIsSpecOpen(true)} />
        </div>
      </main>

      {/* Fixed Footer Navigation Chrome */}
      <SystemFooter onOpenSpec={() => setIsSpecOpen(true)} />

      {/* Architectural Specification Modal */}
      <SpecificationModal
        isOpen={isSpecOpen}
        onClose={() => setIsSpecOpen(false)}
      />
    </div>
  );
};
