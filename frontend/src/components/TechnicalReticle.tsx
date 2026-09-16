import { useEffect, useRef, useState, type FC } from "react";

export const TechnicalReticle: FC = () => {
  const [enabled, setEnabled] = useState(false);
  const ringRef = useRef<HTMLDivElement | null>(null);
  const coreRef = useRef<HTMLDivElement | null>(null);
  const tagRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const isFinePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
    if (!isFinePointer) return;
    setEnabled(true);

    const ring = ringRef.current;
    const core = coreRef.current;
    const tag = tagRef.current;
    if (!ring || !core || !tag) return;

    let mouseX = -100;
    let mouseY = -100;
    let ringX = -100;
    let ringY = -100;
    let isVisible = false;

    function onMouseMove(e: MouseEvent) {
      mouseX = e.clientX;
      mouseY = e.clientY;
      if (!isVisible && core && ring) {
        isVisible = true;
        core.style.opacity = "1";
        ring.style.opacity = "1";
      }
    }

    function onMouseLeave() {
      isVisible = false;
      if (core) core.style.opacity = "0";
      if (ring) ring.style.opacity = "0";
    }

    window.addEventListener("mousemove", onMouseMove, { passive: true });
    window.addEventListener("mouseleave", onMouseLeave);

    let rafId: number;
    function loop() {
      ringX += (mouseX - ringX) * 0.18;
      ringY += (mouseY - ringY) * 0.18;

      if (core) {
        core.style.transform = `translate(${mouseX}px, ${mouseY}px) translate(-50%, -50%)`;
      }
      if (ring) {
        ring.style.transform = `translate(${ringX}px, ${ringY}px) translate(-50%, -50%)`;
      }
      if (tag) {
        tag.style.transform = `translate(${ringX}px, ${ringY}px)`;
      }

      rafId = requestAnimationFrame(loop);
    }
    rafId = requestAnimationFrame(loop);

    function onElementEnter(e: MouseEvent) {
      const target = (e.target as HTMLElement)?.closest(
        "a, button, [role='button'], .ast-node, .interactive-btn, .interactive-link"
      ) as HTMLElement | null;

      if (target) {
        const isCta =
          target.id === "cta-connect-btn" ||
          target.classList.contains("reticle-cta") ||
          target.getAttribute("data-reticle") === "[SYNC // AUTH]";

        if (isCta) {
          document.body.classList.add("reticle-hover-cta");
          document.body.classList.remove("reticle-hover-interactive");
          if (tag) tag.textContent = target.dataset.reticle || "[SYNC // AUTH]";
        } else {
          document.body.classList.add("reticle-hover-interactive");
          document.body.classList.remove("reticle-hover-cta");
          if (tag) tag.textContent = target.dataset.reticle || "[LOCK]";
        }
      }
    }

    function onElementLeave(e: MouseEvent) {
      const target = (e.target as HTMLElement)?.closest(
        "a, button, [role='button'], .ast-node, .interactive-btn, .interactive-link"
      );
      if (target) {
        document.body.classList.remove("reticle-hover-interactive");
        document.body.classList.remove("reticle-hover-cta");
        if (tag) tag.textContent = "[FOCUS]";
      }
    }

    document.addEventListener("mouseover", onElementEnter, { passive: true });
    document.addEventListener("mouseout", onElementLeave, { passive: true });

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("mousemove", onMouseMove);
      window.removeEventListener("mouseleave", onMouseLeave);
      document.removeEventListener("mouseover", onElementEnter);
      document.removeEventListener("mouseout", onElementLeave);
      document.body.classList.remove("reticle-hover-interactive");
      document.body.classList.remove("reticle-hover-cta");
    };
  }, []);

  if (!enabled) return null;

  return (
    <div aria-hidden="true" id="reticle-container">
      <div ref={ringRef} className="reticle-ring" id="reticle-ring" style={{ opacity: 0 }}>
        <span className="reticle-tick reticle-tick-t" />
        <span className="reticle-tick reticle-tick-b" />
        <span className="reticle-tick reticle-tick-l" />
        <span className="reticle-tick reticle-tick-r" />
      </div>
      <div ref={coreRef} className="reticle-core" id="reticle-core" style={{ opacity: 0 }} />
      <div ref={tagRef} className="reticle-tag" id="reticle-tag">
        [FOCUS]
      </div>
    </div>
  );
};
