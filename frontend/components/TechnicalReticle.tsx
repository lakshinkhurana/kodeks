"use client";

import {useEffect,useRef} from "react";
import {GITHUB_APP_INSTALL_URL} from "@/lib/constants";

export function TechnicalReticle() {
  const reticleRef = useRef<HTMLDivElement>(null);
  const labelRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const reticle = reticleRef.current;
    const label = labelRef.current;
    if (!reticle || !label) return;
    const finePointer = matchMedia("(pointer: fine) and (hover: hover)");

    function hide() {
      document.body.classList.remove("reticle-active");
    }

    function track(event: PointerEvent) {
      if (!finePointer.matches || event.pointerType !== "mouse") {
        hide();
        return;
      }
      if (!reticle || !label) return;
      const control = event.target instanceof Element && event.target.closest("a,button,summary,input,.ast-node");
      const install = control instanceof HTMLAnchorElement && control.getAttribute("href") === GITHUB_APP_INSTALL_URL;
      const dragging = control && control.classList.contains("ast-node") && (event.buttons & 1);
      reticle.style.setProperty("--reticle-x", `${event.clientX}px`);
      reticle.style.setProperty("--reticle-y", `${event.clientY}px`);
      reticle.dataset.mode = install ? "install" : control ? "control" : "idle";
      label.textContent = dragging ? "[DRAG // ACTIVE]" : install ? "[SYNC // AUTH]" : "[LOCK]";
      document.body.classList.add("reticle-active");
    }

    window.addEventListener("pointermove", track, {capture:true,passive:true});
    window.addEventListener("pointerdown", track, {capture:true,passive:true});
    window.addEventListener("pointerup", track, {capture:true,passive:true});
    window.addEventListener("blur", hide);
    document.documentElement.addEventListener("pointerleave", hide);
    finePointer.addEventListener("change", hide);
    return () => {
      hide();
      window.removeEventListener("pointermove", track, true);
      window.removeEventListener("pointerdown", track, true);
      window.removeEventListener("pointerup", track, true);
      window.removeEventListener("blur", hide);
      document.documentElement.removeEventListener("pointerleave", hide);
      finePointer.removeEventListener("change", hide);
    };
  }, []);

  return (
    <div ref={reticleRef} className="technical-reticle" aria-hidden="true">
      <span className="reticle-trail">
        <span className="reticle-ring"><i /><i /><i /><i /></span>
        <span ref={labelRef} className="reticle-label" />
      </span>
      <span className="reticle-dot" />
    </div>
  );
}
