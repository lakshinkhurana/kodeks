"use client";

import { useRef, useEffect, useState, useCallback, type FC } from "react";

interface Point {
  x: number;
  y: number;
}

interface Rect {
  cx: number;
  cy: number;
  width: number;
  height: number;
}

interface NodePos {
  x: number; // percentage (0 to 100)
  y: number; // percentage (0 to 100)
}

const INITIAL_POSITIONS: Record<string, NodePos> = {
  node1: { x: 20, y: 32 },
  node2: { x: 50, y: 50 },
  node3: { x: 80, y: 28 },
  node4: { x: 75, y: 75 },
};

const NODE_RETICLES: Record<string, string> = {
  node1: "[AST // NODE 0x4A]",
  node2: "[MUTATION // TARGET]",
  node3: "[INVARIANT // STABLE]",
  node4: "[ANOMALY // RACE COND]",
};

/**
 * Calculates the exact point where a ray from the center of `rect` towards `target`
 * intersects the bounding box of `rect` (with an optional padding offset).
 */
function getRectIntersection(rect: Rect, target: Point, padding: number = 4): Point {
  const dx = target.x - rect.cx;
  const dy = target.y - rect.cy;

  if (Math.abs(dx) < 0.001 && Math.abs(dy) < 0.001) {
    return { x: rect.cx, y: rect.cy };
  }

  const hw = rect.width / 2 + padding;
  const hh = rect.height / 2 + padding;

  const tx = Math.abs(dx) > 0.001 ? hw / Math.abs(dx) : Infinity;
  const ty = Math.abs(dy) > 0.001 ? hh / Math.abs(dy) : Infinity;

  const t = Math.min(tx, ty);

  return {
    x: rect.cx + t * dx,
    y: rect.cy + t * dy,
  };
}

export const AstGraphCanvas: FC = () => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const node1Ref = useRef<HTMLDivElement | null>(null);
  const node2Ref = useRef<HTMLDivElement | null>(null);
  const node3Ref = useRef<HTMLDivElement | null>(null);
  const node4Ref = useRef<HTMLDivElement | null>(null);

  const [positions, setPositions] = useState<Record<string, NodePos>>(INITIAL_POSITIONS);
  const [draggingNode, setDraggingNode] = useState<string | null>(null);
  const [containerSize, setContainerSize] = useState<{ width: number; height: number }>({
    width: 800,
    height: 400,
  });
  const [nodeSizes, setNodeSizes] = useState<Record<string, { width: number; height: number }>>({
    node1: { width: 140, height: 50 },
    node2: { width: 210, height: 62 },
    node3: { width: 160, height: 50 },
    node4: { width: 145, height: 50 },
  });

  const activeDragRef = useRef<{
    nodeId: string;
    startClientX: number;
    startClientY: number;
    startPosX: number;
    startPosY: number;
    containerWidth: number;
    containerHeight: number;
  } | null>(null);

  // Measure container and node sizes on mount and resize
  const measureDimensions = useCallback(() => {
    if (containerRef.current) {
      const rect = containerRef.current.getBoundingClientRect();
      setContainerSize({
        width: rect.width || 800,
        height: rect.height || 400,
      });
    }

    setNodeSizes({
      node1: {
        width: node1Ref.current?.offsetWidth || 140,
        height: node1Ref.current?.offsetHeight || 50,
      },
      node2: {
        width: node2Ref.current?.offsetWidth || 210,
        height: node2Ref.current?.offsetHeight || 62,
      },
      node3: {
        width: node3Ref.current?.offsetWidth || 160,
        height: node3Ref.current?.offsetHeight || 50,
      },
      node4: {
        width: node4Ref.current?.offsetWidth || 145,
        height: node4Ref.current?.offsetHeight || 50,
      },
    });
  }, []);

  useEffect(() => {
    measureDimensions();

    let resizeObserver: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      resizeObserver = new ResizeObserver(() => {
        measureDimensions();
      });
      resizeObserver.observe(containerRef.current);
    }

    window.addEventListener("resize", measureDimensions);
    return () => {
      window.removeEventListener("resize", measureDimensions);
      if (resizeObserver) resizeObserver.disconnect();
    };
  }, [measureDimensions]);

  // Handle 3D perspective tilt on hover (disabled while dragging)
  useEffect(() => {
    const isFinePointer = window.matchMedia("(pointer: fine) and (hover: hover)").matches;
    if (!isFinePointer) return;

    const el = containerRef.current;
    if (!el) return;

    function handleMouseMove(e: MouseEvent) {
      if (activeDragRef.current) return;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const x = (e.clientX - rect.left) / rect.width - 0.5;
      const y = (e.clientY - rect.top) / rect.height - 0.5;

      el.style.transform = `perspective(1000px) rotateX(${y * -4}deg) rotateY(${x * 4}deg)`;
    }

    function handleMouseLeave() {
      if (!el) return;
      el.style.transform = "perspective(1000px) rotateX(0deg) rotateY(0deg)";
    }

    el.addEventListener("mousemove", handleMouseMove);
    el.addEventListener("mouseleave", handleMouseLeave);

    return () => {
      el.removeEventListener("mousemove", handleMouseMove);
      el.removeEventListener("mouseleave", handleMouseLeave);
      document.body.classList.remove("reticle-dragging");
    };
  }, []);

  // Drag interaction handler
  const handlePointerDown = (nodeId: string) => (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    e.stopPropagation();

    const container = containerRef.current;
    if (!container) return;
    const rect = container.getBoundingClientRect();

    activeDragRef.current = {
      nodeId,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startPosX: positions[nodeId].x,
      startPosY: positions[nodeId].y,
      containerWidth: rect.width,
      containerHeight: rect.height,
    };

    setDraggingNode(nodeId);
    document.body.classList.add("reticle-dragging");
    const tagEl = document.getElementById("reticle-tag");
    if (tagEl) {
      tagEl.textContent = "[DRAG // ACTIVE]";
    }

    const onPointerMove = (moveEvent: PointerEvent) => {
      if (!activeDragRef.current) return;
      const { startClientX, startClientY, startPosX, startPosY, containerWidth, containerHeight } =
        activeDragRef.current;

      const dx = ((moveEvent.clientX - startClientX) / containerWidth) * 100;
      const dy = ((moveEvent.clientY - startClientY) / containerHeight) * 100;

      // Keep nodes bounded inside the canvas area
      const newX = Math.max(10, Math.min(90, startPosX + dx));
      const newY = Math.max(12, Math.min(88, startPosY + dy));

      setPositions((prev) => ({
        ...prev,
        [nodeId]: { x: newX, y: newY },
      }));
    };

    const onPointerUp = () => {
      activeDragRef.current = null;
      setDraggingNode(null);
      document.body.classList.remove("reticle-dragging");
      const tagEl = document.getElementById("reticle-tag");
      if (tagEl) {
        tagEl.textContent = NODE_RETICLES[nodeId] || "[LOCK]";
      }
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
    };

    window.addEventListener("pointermove", onPointerMove, { passive: false });
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
  };

  // Compute connected arrow endpoints based on current bounding boxes
  const rect1: Rect = {
    cx: (positions.node1.x / 100) * containerSize.width,
    cy: (positions.node1.y / 100) * containerSize.height,
    width: nodeSizes.node1.width,
    height: nodeSizes.node1.height,
  };

  const rect2: Rect = {
    cx: (positions.node2.x / 100) * containerSize.width,
    cy: (positions.node2.y / 100) * containerSize.height,
    width: nodeSizes.node2.width,
    height: nodeSizes.node2.height,
  };

  const rect3: Rect = {
    cx: (positions.node3.x / 100) * containerSize.width,
    cy: (positions.node3.y / 100) * containerSize.height,
    width: nodeSizes.node3.width,
    height: nodeSizes.node3.height,
  };

  const rect4: Rect = {
    cx: (positions.node4.x / 100) * containerSize.width,
    cy: (positions.node4.y / 100) * containerSize.height,
    width: nodeSizes.node4.width,
    height: nodeSizes.node4.height,
  };

  // Arrow 1: Node 1 -> Node 2
  const a1Start = getRectIntersection(rect1, { x: rect2.cx, y: rect2.cy }, 3);
  const a1End = getRectIntersection(rect2, { x: rect1.cx, y: rect1.cy }, 7);

  // Arrow 2: Node 2 -> Node 3
  const a2Start = getRectIntersection(rect2, { x: rect3.cx, y: rect3.cy }, 3);
  const a2End = getRectIntersection(rect3, { x: rect2.cx, y: rect2.cy }, 7);

  // Arrow 3: Node 2 -> Node 4
  const a3Start = getRectIntersection(rect2, { x: rect4.cx, y: rect4.cy }, 3);
  const a3End = getRectIntersection(rect4, { x: rect2.cx, y: rect2.cy }, 7);

  return (
    <div
      ref={containerRef}
      id="ast-canvas"
      className="relative w-full h-[320px] sm:h-[380px] md:h-[420px] border border-outline-variant/30 bg-surface-container-lowest scrollbar-none flex items-center justify-center transition-transform duration-500 ease-out overflow-hidden select-none"
      style={{ transform: "perspective(1000px) rotateX(0deg) rotateY(0deg)" }}
    >
      <div className="relative w-full h-full min-h-[320px] sm:min-h-[360px] md:min-h-[400px] flex items-center justify-center overflow-hidden">
        {/* SVG Grid & Excalidraw-inspired Dynamic Connected Arrows */}
        <svg
          className="absolute inset-0 w-full h-full pointer-events-none"
          viewBox={`0 0 ${containerSize.width} ${containerSize.height}`}
          width="100%"
          height="100%"
        >
          <defs>
            <pattern height="32" id="grid-pattern" patternUnits="userSpaceOnUse" width="32">
              <path d="M 32 0 L 0 0 0 32" fill="none" strokeWidth="0.5" className="stroke-outline-variant/20" />
            </pattern>

            {/* Primary fixed neon arrowhead */}
            <marker
              id="arrow-primary"
              viewBox="0 0 10 10"
              refX="7"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto"
            >
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#d4ff00" fillOpacity="0.85" />
            </marker>

            {/* Secondary outline arrowhead */}
            <marker
              id="arrow-outline"
              viewBox="0 0 10 10"
              refX="7"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto"
            >
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#6b7280" fillOpacity="0.85" />
            </marker>

            {/* Anomaly error arrowhead */}
            <marker
              id="arrow-error"
              viewBox="0 0 10 10"
              refX="7"
              refY="5"
              markerWidth="6"
              markerHeight="6"
              orient="auto"
            >
              <path d="M 0 1.5 L 8 5 L 0 8.5 z" fill="#ff5252" fillOpacity="0.9" />
            </marker>
          </defs>

          {/* Background Grid */}
          <rect fill="url(#grid-pattern)" height="100%" width="100%" />

          {/* Arrow 1: Node 1 (SocketRegistry) -> Node 2 (ConnectionPool.drain) */}
          <line
            x1={a1Start.x}
            y1={a1Start.y}
            x2={a1End.x}
            y2={a1End.y}
            className="stroke-primary-fixed/50 stroke-dasharray-2"
            stroke="currentColor"
            strokeWidth="1.5"
            markerEnd="url(#arrow-primary)"
          />

          {/* Arrow 2: Node 2 (ConnectionPool.drain) -> Node 3 (TelemetryBroadcaster) */}
          <line
            x1={a2Start.x}
            y1={a2Start.y}
            x2={a2End.x}
            y2={a2End.y}
            className="stroke-outline-variant/70 stroke-dasharray-2"
            stroke="currentColor"
            strokeWidth="1.5"
            markerEnd="url(#arrow-outline)"
          />

          {/* Arrow 3: Node 2 (ConnectionPool.drain) -> Node 4 (AsyncSocketRetry - Anomaly) */}
          <line
            x1={a3Start.x}
            y1={a3Start.y}
            x2={a3End.x}
            y2={a3End.y}
            className="stroke-error/80"
            stroke="#ff5252"
            strokeWidth="1.5"
            markerEnd="url(#arrow-error)"
          />
        </svg>

        {/* Node 1: SocketRegistry */}
        <div
          ref={node1Ref}
          onPointerDown={handlePointerDown("node1")}
          data-reticle={draggingNode === "node1" ? "[DRAG // ACTIVE]" : "[AST // NODE 0x4A]"}
          className={`ast-node absolute bg-surface-container px-2 sm:px-space-sm py-1 sm:py-space-xs border border-outline-variant/50 flex flex-col gap-0.5 shadow-lg select-none touch-none transition-shadow duration-200 z-10 ${
            draggingNode === "node1"
              ? "z-30 shadow-[0_0_20px_rgba(212,255,0,0.3)] border-primary-fixed ring-1 ring-primary-fixed/50"
              : "hover:border-outline-variant/80 hover:scale-[1.02]"
          }`}
          style={{
            left: `${positions.node1.x}%`,
            top: `${positions.node1.y}%`,
            transform: "translate(-50%, -50%)",
          }}
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-outline tracking-widest uppercase pointer-events-none">
            AST::GraphNode
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-primary font-semibold truncate max-w-[120px] sm:max-w-none pointer-events-none">
            SocketRegistry
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-primary-fixed pointer-events-none">
            EXPORTED_SYM [0x4A]
          </span>
        </div>

        {/* Node 2: ConnectionPool.drain() (Delta Target) */}
        <div
          ref={node2Ref}
          onPointerDown={handlePointerDown("node2")}
          data-reticle={draggingNode === "node2" ? "[DRAG // ACTIVE]" : "[MUTATION // TARGET]"}
          className={`ast-node absolute bg-surface-container-high px-2.5 sm:px-space-md py-1.5 sm:py-space-sm border-2 border-primary-fixed flex flex-col gap-0.5 sm:gap-1 shadow-[0_0_20px_rgba(212,255,0,0.15)] select-none touch-none transition-shadow duration-200 z-20 ${
            draggingNode === "node2"
              ? "z-30 shadow-[0_0_28px_rgba(212,255,0,0.4)] ring-2 ring-primary-fixed/70"
              : "hover:scale-[1.02]"
          }`}
          style={{
            left: `${positions.node2.x}%`,
            top: `${positions.node2.y}%`,
            transform: "translate(-50%, -50%)",
          }}
        >
          <div className="flex items-center justify-between gap-1.5 sm:gap-space-md pointer-events-none">
            <span className="font-label-meta text-[8px] sm:text-[10px] text-primary-fixed uppercase tracking-wider font-bold truncate">
              DELTA TARGET (PR #1420)
            </span>
            <span className="w-1.5 h-1.5 sm:w-2 sm:h-2 rounded-full bg-primary-fixed shadow-[0_0_6px_#d4ff00] shrink-0" />
          </div>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-primary font-bold truncate pointer-events-none">
            ConnectionPool.drain()
          </span>
          <span className="font-label-code text-[8px] sm:text-[9px] md:text-label-meta text-secondary-fixed-dim truncate pointer-events-none">
            MUTATION: DISPOSE_AFTER_TIMEOUT
          </span>
        </div>

        {/* Node 3: TelemetryBroadcaster */}
        <div
          ref={node3Ref}
          onPointerDown={handlePointerDown("node3")}
          data-reticle={draggingNode === "node3" ? "[DRAG // ACTIVE]" : "[INVARIANT // STABLE]"}
          className={`ast-node absolute bg-surface-container px-2 sm:px-space-sm py-1 sm:py-space-xs border border-outline-variant/40 flex flex-col gap-0.5 opacity-90 select-none touch-none transition-shadow duration-200 z-10 ${
            draggingNode === "node3"
              ? "z-30 opacity-100 shadow-[0_0_20px_rgba(255,255,255,0.2)] border-outline ring-1 ring-outline/50"
              : "hover:opacity-100 hover:scale-[1.02]"
          }`}
          style={{
            left: `${positions.node3.x}%`,
            top: `${positions.node3.y}%`,
            transform: "translate(-50%, -50%)",
          }}
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-outline tracking-widest uppercase pointer-events-none">
            DepCycle::Pass
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-secondary-fixed truncate max-w-[110px] sm:max-w-none pointer-events-none">
            TelemetryBroadcaster
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-secondary-container pointer-events-none">
            INVARIANT_STABLE
          </span>
        </div>

        {/* Node 4: AsyncSocketRetry (Anomaly) */}
        <div
          ref={node4Ref}
          onPointerDown={handlePointerDown("node4")}
          data-reticle={draggingNode === "node4" ? "[DRAG // ACTIVE]" : "[ANOMALY // RACE COND]"}
          className={`ast-node absolute bg-error-container/40 border border-error px-2 sm:px-space-sm py-1 sm:py-space-xs flex flex-col gap-0.5 select-none touch-none transition-shadow duration-200 z-10 ${
            draggingNode === "node4"
              ? "z-30 shadow-[0_0_24px_rgba(255,82,82,0.4)] ring-1 ring-error/50"
              : "animate-pulse hover:scale-[1.02]"
          }`}
          style={{
            left: `${positions.node4.x}%`,
            top: `${positions.node4.y}%`,
            transform: "translate(-50%, -50%)",
          }}
        >
          <span className="font-label-meta text-[8px] sm:text-[9px] text-error tracking-widest uppercase pointer-events-none">
            CallTrace::Anomaly
          </span>
          <span className="font-label-code text-[11px] sm:text-xs md:text-label-code text-error font-semibold truncate max-w-[110px] sm:max-w-none pointer-events-none">
            AsyncSocketRetry
          </span>
          <span className="font-label-meta text-[7px] sm:text-[8px] text-error pointer-events-none">
            RACE: CLOSED_REF_CALL
          </span>
        </div>

        {/* Bottom Legend */}
        <div className="absolute bottom-2.5 left-2.5 sm:bottom-3 sm:left-3 bg-surface-container-lowest/90 backdrop-blur-sm border border-outline-variant/30 p-1 sm:p-space-xs flex flex-wrap items-center gap-2 sm:gap-space-md z-20 pointer-events-none">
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
