"use client";

import { useState, useEffect, useRef } from "react";

export interface ScrollTelemetry {
  dialecticIndex: string;
  depth: string;
  frame: string;
  scrollFraction: number;
  heroShift: {
    kodX: number;
    kodY: number;
    eksX: number;
    eksY: number;
  };
}

export function useScrollTelemetry(): ScrollTelemetry {
  const [telemetry, setTelemetry] = useState<ScrollTelemetry>({
    dialecticIndex: "0.994",
    depth: "LAT.00 // DEPTH.01",
    frame: "FRAME_01",
    scrollFraction: 0,
    heroShift: { kodX: 0, kodY: 0, eksX: 0, eksY: 0 },
  });

  const stateRef = useRef(telemetry);
  stateRef.current = telemetry;

  useEffect(() => {
    const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const isFinePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;

    let currentScroll = window.scrollY;
    let targetScroll = window.scrollY;
    let maxScroll = 1;

    function updateDimensions() {
      maxScroll = Math.max(1, document.documentElement.scrollHeight - window.innerHeight);
    }
    updateDimensions();

    window.addEventListener("resize", updateDimensions, { passive: true });
    window.addEventListener("load", updateDimensions, { passive: true });

    let isWheeling = false;
    let wheelTimeout: ReturnType<typeof setTimeout> | null = null;

    function onWheel(e: WheelEvent) {
      if (prefersReducedMotion || !isFinePointer) return;
      targetScroll = Math.max(0, Math.min(maxScroll, targetScroll + e.deltaY));
      isWheeling = true;
      if (wheelTimeout) clearTimeout(wheelTimeout);
      wheelTimeout = setTimeout(() => {
        isWheeling = false;
      }, 180);
    }

    function onScroll() {
      if (!isWheeling) {
        targetScroll = window.scrollY;
      }
    }

    if (!prefersReducedMotion && isFinePointer) {
      window.addEventListener("wheel", onWheel, { passive: true });
    }
    window.addEventListener("scroll", onScroll, { passive: true });

    let rafId: number;
    function loop() {
      if (!prefersReducedMotion && isFinePointer && isWheeling) {
        currentScroll += (targetScroll - currentScroll) * 0.08;
        if (Math.abs(targetScroll - currentScroll) > 0.5) {
          window.scrollTo(0, currentScroll);
        } else {
          currentScroll = targetScroll;
        }
      } else {
        currentScroll = window.scrollY;
        targetScroll = window.scrollY;
      }

      const frac = Math.max(0, Math.min(1, currentScroll / (maxScroll || 1)));
      const dialVal = (0.994 - frac * 0.08).toFixed(3);
      const depthVal = Math.floor(frac * 89) + 1;
      const frameVal = Math.floor(frac * 42) + 1;

      let kodX = 0;
      let kodY = 0;
      let eksX = 0;
      let eksY = 0;

      if (!prefersReducedMotion) {
        const heroProgress = Math.min(1.5, currentScroll / (window.innerHeight || 1));
        kodX = Math.max(-20, heroProgress * -15);
        kodY = heroProgress * 18;
        eksX = Math.min(20, heroProgress * 15);
        eksY = heroProgress * -10;
      }

      const formattedDepth = `LAT.00 // DEPTH.${depthVal < 10 ? "0" + depthVal : depthVal}`;
      const formattedFrame = `FRAME_${frameVal < 10 ? "0" + frameVal : frameVal}`;

      // Update state when meaningful change occurs
      if (
        Math.abs(frac - stateRef.current.scrollFraction) > 0.005 ||
        dialVal !== stateRef.current.dialecticIndex ||
        formattedFrame !== stateRef.current.frame
      ) {
        setTelemetry({
          dialecticIndex: dialVal,
          depth: formattedDepth,
          frame: formattedFrame,
          scrollFraction: frac,
          heroShift: { kodX, kodY, eksX, eksY },
        });
      }

      rafId = requestAnimationFrame(loop);
    }

    rafId = requestAnimationFrame(loop);

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("resize", updateDimensions);
      window.removeEventListener("load", updateDimensions);
      window.removeEventListener("wheel", onWheel);
      window.removeEventListener("scroll", onScroll);
      if (wheelTimeout) clearTimeout(wheelTimeout);
    };
  }, []);

  return telemetry;
}
