"use client";

import { useState, type FC, type ReactNode } from "react";
import dynamic from "next/dynamic";
import { SystemHeader } from "@/components/SystemHeader";
import { SystemFooter } from "@/components/SystemFooter";
import { CTASection } from "@/components/CTASection";
import { SpecificationModal } from "@/components/SpecificationModal";
import { useScrollTelemetry } from "@/hooks/useScrollTelemetry";
import { useMissionClock } from "@/hooks/useMissionClock";

// Dynamically import SSR-unsafe WebGL and client-only cursor components
const ShaderBackground = dynamic(
  () => import("@/components/ShaderBackground").then((mod) => mod.ShaderBackground),
  { ssr: false }
);

const TechnicalReticle = dynamic(
  () => import("@/components/TechnicalReticle").then((mod) => mod.TechnicalReticle),
  { ssr: false }
);

const HeroScene = dynamic(
  () => import("@/components/HeroScene").then((mod) => mod.HeroScene),
  { ssr: false }
);

interface LandingPageClientProps {
  children?: ReactNode;
}

export const LandingPageClient: FC<LandingPageClientProps> = ({ children }) => {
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

          {/* Composed Sections (Server & Client Components) */}
          {children}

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
