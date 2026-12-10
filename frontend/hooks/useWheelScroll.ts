import {useEffect} from "react";

const wheelDuration = 110;

export function useWheelScroll() {
  useEffect(() => {
    const finePointer = window.matchMedia("(pointer: fine) and (hover: hover)");
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    let start = 0;
    let target = 0;
    let elapsed = 0;
    let lastFrame = 0;
    let lastY = 0;

    function stop() {
      cancelAnimationFrame(frame);
      frame = 0;
    }

    function move(now: number) {
      if (window.scrollY !== lastY || reducedMotion.matches) {
        stop();
        return;
      }

      elapsed += Math.max(0, Math.min(34, now - lastFrame));
      lastFrame = now;
      const progress = Math.min(1, elapsed / wheelDuration);
      const amount = 1 - (1 - progress) ** 2;
      window.scrollTo({top: start + (target - start) * amount, behavior: "instant"});
      lastY = window.scrollY;
      frame = progress < 1 ? requestAnimationFrame(move) : 0;
    }

    function onWheel(event: WheelEvent) {
      const mode = event.deltaMode;
      const nativeInput = !finePointer.matches || reducedMotion.matches || !event.cancelable || event.defaultPrevented ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || Math.abs(event.deltaX) >= Math.abs(event.deltaY);
      if (nativeInput || document.querySelector("dialog[open]")) {
        stop();
        return;
      }

      const nestedScroll = event.composedPath().some(element => element instanceof HTMLElement &&
        element !== document.body && element !== document.documentElement &&
        (element.matches("input,textarea,select,[contenteditable='true']") ||
          (element.scrollHeight > element.clientHeight && /auto|scroll/.test(getComputedStyle(element).overflowY))));
      if (nestedScroll) {
        stop();
        return;
      }

      const unit = mode === WheelEvent.DOM_DELTA_LINE ? 16 : mode === WheelEvent.DOM_DELTA_PAGE ? window.innerHeight : 1;
      const delta = event.deltaY * unit;
      const y = window.scrollY;
      const continuing = frame !== 0 && y === lastY && Math.sign(target - y) === Math.sign(delta);
      const limit = document.documentElement.scrollHeight - window.innerHeight;
      const next = Math.max(0, Math.min(limit, (continuing ? target : y) + delta));
      if (next === y && !continuing) {
        stop();
        return;
      }

      // The wheel event or the animation owns each scroll, so their movement never stacks.
      event.preventDefault();
      start = lastY = y;
      target = next;
      elapsed = 0;
      lastFrame = performance.now() - 12;
      if (!frame) frame = requestAnimationFrame(move);
    }

    window.addEventListener("wheel", onWheel, {passive: false});
    window.addEventListener("keydown", stop);
    window.addEventListener("pointerdown", stop, {passive: true});
    return () => {
      stop();
      window.removeEventListener("wheel", onWheel);
      window.removeEventListener("keydown", stop);
      window.removeEventListener("pointerdown", stop);
    };
  }, []);
}
