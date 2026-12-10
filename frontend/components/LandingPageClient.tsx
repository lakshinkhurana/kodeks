"use client";

import { useState, type FC, type ReactNode } from "react";
import dynamic from "next/dynamic";
import { SystemHeader } from "@/components/SystemHeader";
import { SystemFooter } from "@/components/SystemFooter";
import { CTASection } from "@/components/CTASection";
import { HeroScene } from "@/components/HeroScene";
import { SpecificationModal } from "@/components/SpecificationModal";
import { TechnicalReticle } from "@/components/TechnicalReticle";
import { useWheelScroll } from "@/hooks/useWheelScroll";

const ShaderBackground = dynamic(
  () => import("@/components/ShaderBackground").then((mod) => mod.ShaderBackground),
  { ssr: false }
);

interface LandingPageClientProps {
  children?: ReactNode;
}

export const LandingPageClient: FC<LandingPageClientProps> = ({ children }) => {
  const [isSpecOpen, setIsSpecOpen] = useState(false);
  const openSpec = () => setIsSpecOpen(true);
  useWheelScroll();

  return (
    <>
      <TechnicalReticle />
      <a href="#scroll-content" className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[60] focus:rounded focus:bg-primary-fixed focus:px-4 focus:py-3 focus:font-semibold focus:text-on-primary-fixed">
        Skip to content
      </a>
      <SystemHeader onOpenSpec={openSpec} />
      <main id="scroll-content" tabIndex={-1}>
        <div className="relative isolate">
          <ShaderBackground />
          <HeroScene />
        </div>
        {children}
        <CTASection onOpenSpec={openSpec} />
      </main>
      <SystemFooter onOpenSpec={openSpec} />
      <SpecificationModal isOpen={isSpecOpen} onClose={() => setIsSpecOpen(false)} />
    </>
  );
};
