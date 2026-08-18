import { useEffect, useRef } from "react";

export default function FrostedGlassReveal() {
  const overlayRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const overlay = overlayRef.current;
    if (!overlay || !window.matchMedia("(pointer: fine)").matches) return undefined;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let targetX = window.innerWidth * 0.64;
    let targetY = window.innerHeight * 0.46;
    let currentX = targetX;
    let currentY = targetY;
    let frameId = 0;

    const setPosition = () => {
      overlay.style.setProperty("--reveal-x", `${currentX}px`);
      overlay.style.setProperty("--reveal-y", `${currentY}px`);
    };
    const handlePointerMove = (event: PointerEvent) => {
      targetX = event.clientX;
      targetY = event.clientY;
      if (reducedMotion) {
        currentX = targetX;
        currentY = targetY;
        setPosition();
      }
    };
    const animate = () => {
      currentX += (targetX - currentX) * 0.13;
      currentY += (targetY - currentY) * 0.13;
      setPosition();
      frameId = window.requestAnimationFrame(animate);
    };

    setPosition();
    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    if (!reducedMotion) animate();
    return () => {
      window.cancelAnimationFrame(frameId);
      window.removeEventListener("pointermove", handlePointerMove);
    };
  }, []);

  return <div ref={overlayRef} className="frosted-glass-reveal" aria-hidden="true" />;
}
