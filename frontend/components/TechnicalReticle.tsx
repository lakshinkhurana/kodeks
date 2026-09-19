"use client";

import { useEffect, useRef, useState, type FC } from "react";

export const TechnicalReticle: FC = () => {
  const [enabled, setEnabled] = useState(false);
  const followerRef = useRef<HTMLDivElement | null>(null);
  const coreRef = useRef<HTMLDivElement | null>(null);
  const tagRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const isFinePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
    if (isFinePointer) {
      setEnabled(true);
    }
  }, []);

  useEffect(() => {
    if (!enabled) return;

    const follower = followerRef.current;
    const core = coreRef.current;
    const tag = tagRef.current;
    if (!follower || !core || !tag) return;

    let mouseX = -100;
    let mouseY = -100;
    let ringX = -100;
    let ringY = -100;
    let isVisible = false;

    function updatePosition(clientX: number, clientY: number) {
      if (!isVisible) {
        isVisible = true;
        mouseX = clientX;
        mouseY = clientY;
        ringX = clientX;
        ringY = clientY;
        if (core) core.style.opacity = "1";
        if (follower) follower.style.opacity = "1";
      } else {
        mouseX = clientX;
        mouseY = clientY;
      }
    }

    function onPointerMove(e: PointerEvent) {
      updatePosition(e.clientX, e.clientY);
    }

    function onMouseMove(e: MouseEvent) {
      updatePosition(e.clientX, e.clientY);
    }

    function onPointerDown(e: PointerEvent) {
      updatePosition(e.clientX, e.clientY);
    }

    function onMouseLeave() {
      isVisible = false;
      if (core) core.style.opacity = "0";
      if (follower) follower.style.opacity = "0";
    }

    // Capture phase listeners ensure updates are never blocked by element-level stopPropagation or preventDefault
    window.addEventListener("pointermove", onPointerMove, { passive: true, capture: true });
    window.addEventListener("pointerdown", onPointerDown, { passive: true, capture: true });
    window.addEventListener("mousemove", onMouseMove, { passive: true, capture: true });
    window.addEventListener("mouseleave", onMouseLeave);

    let rafId: number;
    function loop() {
      ringX += (mouseX - ringX) * 0.18;
      ringY += (mouseY - ringY) * 0.18;

      if (core) {
        core.style.transform = `translate3d(${mouseX}px, ${mouseY}px, 0) translate(-50%, -50%)`;
      }
      if (follower) {
        follower.style.transform = `translate3d(${ringX}px, ${ringY}px, 0)`;
      }

      rafId = requestAnimationFrame(loop);
    }
    rafId = requestAnimationFrame(loop);

    function onElementEnter(e: Event) {
      if (document.body.classList.contains("reticle-dragging")) return;

      const target = (e.target as HTMLElement)?.closest(
        "a, button, [role='button'], [data-reticle], .ast-node, .interactive-btn, .interactive-link"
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

    function onElementLeave(e: Event) {
      if (document.body.classList.contains("reticle-dragging")) return;

      const target = (e.target as HTMLElement)?.closest(
        "a, button, [role='button'], [data-reticle], .ast-node, .interactive-btn, .interactive-link"
      );
      if (target) {
        document.body.classList.remove("reticle-hover-interactive");
        document.body.classList.remove("reticle-hover-cta");
        if (tag) tag.textContent = "[FOCUS]";
      }
    }

    document.addEventListener("mouseover", onElementEnter, { passive: true });
    document.addEventListener("mouseout", onElementLeave, { passive: true });
    document.addEventListener("pointerover", onElementEnter, { passive: true });
    document.addEventListener("pointerout", onElementLeave, { passive: true });

    return () => {
      cancelAnimationFrame(rafId);
      window.removeEventListener("pointermove", onPointerMove, { capture: true });
      window.removeEventListener("pointerdown", onPointerDown, { capture: true });
      window.removeEventListener("mousemove", onMouseMove, { capture: true });
      window.removeEventListener("mouseleave", onMouseLeave);
      document.removeEventListener("mouseover", onElementEnter);
      document.removeEventListener("mouseout", onElementLeave);
      document.removeEventListener("pointerover", onElementEnter);
      document.removeEventListener("pointerout", onElementLeave);
      document.body.classList.remove("reticle-hover-interactive");
      document.body.classList.remove("reticle-hover-cta");
      document.body.classList.remove("reticle-dragging");
    };
  }, [enabled]);

  if (!enabled) return null;

  return (
    <div aria-hidden="true" id="reticle-container">
      <div
        ref={followerRef}
        className="reticle-ring-follower"
        id="reticle-follower"
        style={{ opacity: 0 }}
      >
        <div className="reticle-ring" id="reticle-ring">
          <span className="reticle-tick reticle-tick-t" />
          <span className="reticle-tick reticle-tick-b" />
          <span className="reticle-tick reticle-tick-l" />
          <span className="reticle-tick reticle-tick-r" />
        </div>
        <div ref={tagRef} className="reticle-tag" id="reticle-tag">
          [FOCUS]
        </div>
      </div>
      <div ref={coreRef} className="reticle-core" id="reticle-core" style={{ opacity: 0 }} />
    </div>
  );
};
