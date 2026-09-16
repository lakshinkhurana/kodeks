import { useRef, useEffect, type FC } from "react";

export const AstGraphCanvas: FC = () => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const node1Ref = useRef<HTMLDivElement | null>(null);
  const node2Ref = useRef<HTMLDivElement | null>(null);
  const node3Ref = useRef<HTMLDivElement | null>(null);
  const node4Ref = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const isFinePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
    if (!isFinePointer) return;

    const el = containerRef.current;
    if (!el) return;

    const nodes = [node1Ref.current, node2Ref.current, node3Ref.current, node4Ref.current];

    function handleMouseMove(e: MouseEvent) {
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width - 0.5;
      const y = (e.clientY - rect.top) / rect.height - 0.5;

      el.style.transform = `perspective(1000px) rotateX(${y * -4}deg) rotateY(${x * 4}deg)`;

      nodes.forEach((node, i) => {
        if (!node) return;
        const depth = (i + 1) * 2.5;
        node.style.transform = `translate(${x * depth}px, ${y * depth}px)`;
      });
    }

    function handleMouseLeave() {
      if (!el) return;
      el.style.transform = "perspective(1000px) rotateX(0deg) rotateY(0deg)";
      nodes.forEach((node) => {
        if (!node) return;
        node.style.transform = "translate(0, 0)";
      });
    }

    el.addEventListener("mousemove", handleMouseMove);
    el.addEventListener("mouseleave", handleMouseLeave);

    return () => {
      el.removeEventListener("mousemove", handleMouseMove);
      el.removeEventListener("mouseleave", handleMouseLeave);
    };
  }, []);

  return (
    <div
      ref={containerRef}
      id="ast-canvas"
      className="relative w-full h-[320px] sm:h-[380px] md:h-[420px] border border-outline-variant/30 bg-surface-container-lowest scrollbar-none flex items-center justify-center transition-transform duration-500 ease-out overflow-hidden select-none"
      style={{ transform: "perspective(1000px) rotateX(0deg) rotateY(0deg)" }}
    >
      <div className="relative w-full h-full min-h-[320px] sm:min-h-[360px] md:min-h-[400px] flex items-center justify-center overflow-hidden">
        {/* SVG Grid & Graph Edge Connections */}
        <svg
          className="absolute inset-0 w-full h-full stroke-outline-variant/20 pointer-events-none"
          height="100%"
          width="100%"
        >
          <defs>
            <pattern height="32" id="grid-pattern" patternUnits="userSpaceOnUse" width="32">
              <path d="M 32 0 L 0 0 0 32" fill="none" strokeWidth="0.5" />
            </pattern>
          </defs>
          <rect fill="url(#grid-pattern)" height="100%" width="100%" />
          <line
            className="stroke-primary-fixed/40 stroke-dasharray-2"
            stroke="currentColor"
            strokeWidth="1"
            x1="20%"
            x2="50%"
            y1="32%"
            y2="50%"
          />
          <line
            className="stroke-outline-variant/60 stroke-dasharray-2"
            stroke="currentColor"
            strokeWidth="1"
            x1="50%"
            x2="78%"
            y1="50%"
            y2="28%"
          />
          <line
            className="stroke-error/70"
            stroke="currentColor"
            strokeWidth="1.5"
            x1="50%"
            x2="75%"
            y1="50%"
            y2="75%"
          />
        </svg>

        {/* Node 1: SocketRegistry */}
        <div
          ref={node1Ref}
          data-reticle="[AST // NODE 0x4A]"
          className="ast-node absolute top-[32%] left-[18%] sm:left-[20%] -translate-x-1/2 -translate-y-1/2 bg-surface-container px-2 sm:px-space-sm py-1 sm:py-space-xs border border-outline-variant/50 flex flex-col gap-0.5 shadow-lg transition-transform duration-300 hover:scale-105 z-10 cursor-pointer"
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-outline tracking-widest uppercase">
            AST::GraphNode
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-primary font-semibold truncate max-w-[120px] sm:max-w-none">
            SocketRegistry
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-primary-fixed">
            EXPORTED_SYM [0x4A]
          </span>
        </div>

        {/* Node 2: ConnectionPool.drain() (Delta Target) */}
        <div
          ref={node2Ref}
          data-reticle="[MUTATION // TARGET]"
          className="ast-node absolute top-[50%] left-[50%] -translate-x-1/2 -translate-y-1/2 bg-surface-container-high px-2.5 sm:px-space-md py-1.5 sm:py-space-sm border-2 border-primary-fixed flex flex-col gap-0.5 sm:gap-1 shadow-[0_0_20px_rgba(212,255,0,0.15)] z-20 cursor-pointer"
        >
          <div className="flex items-center justify-between gap-1.5 sm:gap-space-md">
            <span className="font-label-meta text-[8px] sm:text-[10px] text-primary-fixed uppercase tracking-wider font-bold truncate">
              DELTA TARGET (PR #1420)
            </span>
            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 rounded-full bg-primary-fixed shadow-[0_0_6px_#d4ff00] shrink-0" />
          </div>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-primary font-bold truncate">
            ConnectionPool.drain()
          </span>
          <span className="font-label-code text-[8px] sm:text-[9px] md:text-label-meta text-secondary-fixed-dim truncate">
            MUTATION: DISPOSE_AFTER_TIMEOUT
          </span>
        </div>

        {/* Node 3: TelemetryBroadcaster */}
        <div
          ref={node3Ref}
          data-reticle="[INVARIANT // STABLE]"
          className="ast-node absolute top-[28%] left-[80%] -translate-x-1/2 -translate-y-1/2 bg-surface-container px-2 sm:px-space-sm py-1 sm:py-space-xs border border-outline-variant/40 flex flex-col gap-0.5 opacity-90 z-10 cursor-pointer"
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-outline tracking-widest uppercase">
            DepCycle::Pass
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-secondary-fixed truncate max-w-[110px] sm:max-w-none">
            TelemetryBroadcaster
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-secondary-container">
            INVARIANT_STABLE
          </span>
        </div>

        {/* Node 4: AsyncSocketRetry (Anomaly) */}
        <div
          ref={node4Ref}
          data-reticle="[ANOMALY // RACE COND]"
          className="ast-node absolute top-[75%] left-[75%] -translate-x-1/2 -translate-y-1/2 bg-error-container/40 border border-error px-2 sm:px-space-sm py-1 sm:py-space-xs flex flex-col gap-0.5 animate-pulse z-10 cursor-pointer"
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-error tracking-widest uppercase">
            CallTrace::Anomaly
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-error font-semibold truncate max-w-[110px] sm:max-w-none">
            AsyncSocketRetry
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-error">
            RACE: CLOSED_REF_CALL
          </span>
        </div>

        {/* Bottom Legend */}
        <div className="absolute bottom-2.5 left-2.5 sm:bottom-3 sm:left-3 bg-surface-container-lowest/90 backdrop-blur-sm border border-outline-variant/30 p-1 sm:p-space-xs flex flex-wrap items-center gap-2 sm:gap-space-md z-20">
          <div className="flex items-center gap-1.5">
            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 bg-primary-fixed" />
            <span className="font-label-meta text-[8px] sm:text-[10px] text-secondary-fixed uppercase">
              Graph Node
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 bg-error" />
            <span className="font-label-meta text-[8px] sm:text-[10px] text-secondary-fixed uppercase">
              Context Invalidation
            </span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 bg-outline" />
            <span className="font-label-meta text-[8px] sm:text-[10px] text-secondary-fixed uppercase">
              Static AST Pass
            </span>
          </div>
        </div>
      </div>
    </div>
  );
};
