"use client";

import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

interface Point { x: number; y: number }
interface Size { width: number; height: number }

const nodes = {
  registry: { name: "SocketRegistry.close_all()", label: "Caller", x: 25, y: 20 },
  pool: { name: "ConnectionPool.drain()", label: "Changed method", x: 50, y: 43 },
  telemetry: { name: "TelemetryBroadcaster.report_close()", label: "Telemetry dependency", x: 73, y: 66 },
  retry: { name: "AsyncSocketRetry.schedule()", label: "Retry after close", x: 30, y: 86 },
};

type NodeId = keyof typeof nodes;
type Rect = Point & Size;
const nodeIds = Object.keys(nodes) as NodeId[];

const connections = [
  { from: "registry", to: "pool", color: "#d4ff00" },
  { from: "pool", to: "telemetry", color: "#9ca3af" },
  { from: "pool", to: "retry", color: "#ff5252" },
] as const;

const keyboardOffsets: Record<string, Point> = {
  ArrowLeft: { x: -12, y: 0 },
  ArrowRight: { x: 12, y: 0 },
  ArrowUp: { x: 0, y: -12 },
  ArrowDown: { x: 0, y: 12 },
};

function edgePoint(rect: Rect, target: Point, gap: number): Point {
  const dx = target.x - rect.x;
  const dy = target.y - rect.y;
  if (!dx && !dy) return rect;

  const ratio = Math.min((rect.width / 2 + gap) / Math.abs(dx), (rect.height / 2 + gap) / Math.abs(dy));
  return { x: rect.x + dx * ratio, y: rect.y + dy * ratio };
}

function fitCenter(position: number, length: number, nodeLength: number) {
  const padding = Math.min(nodeLength / 2 + 5, length / 2);
  return Math.max(padding, Math.min(length - padding, position));
}

export function AstGraphCanvas() {
  const canvas = useRef<HTMLDivElement>(null);
  const nodeRefs = useRef<Partial<Record<NodeId, HTMLDivElement>>>({});
  const drag = useRef<{ nodeId: NodeId; pointerId: number; x: number; y: number } | null>(null);
  const [positions, setPositions] = useState<Record<NodeId, Point>>(nodes);
  const [dragging, setDragging] = useState<NodeId | null>(null);
  const [layout, setLayout] = useState<{ frame: Size; sizes: Partial<Record<NodeId, Size>> }>({
    frame: { width: 800, height: 320 },
    sizes: {},
  });

  useEffect(() => {
    const frame = canvas.current;
    if (!frame) return;

    function measure() {
      if (!frame) return;
      const sizes: Partial<Record<NodeId, Size>> = {};
      for (const id of nodeIds) {
        const node = nodeRefs.current[id];
        if (node) sizes[id] = { width: node.offsetWidth, height: node.offsetHeight };
      }
      setLayout({ frame: { width: frame.clientWidth || 800, height: frame.clientHeight || 320 }, sizes });
    }

    measure();
    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", measure);
      return () => window.removeEventListener("resize", measure);
    }

    const observer = new ResizeObserver(measure);
    observer.observe(frame);
    for (const node of Object.values(nodeRefs.current)) observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const { frame, sizes } = layout;

  function nodeRect(id: NodeId): Rect {
    const { width, height } = sizes[id] ?? { width: 160, height: 44 };
    return {
      width,
      height,
      x: fitCenter(positions[id].x * frame.width / 100, frame.width, width),
      y: fitCenter(positions[id].y * frame.height / 100, frame.height, height),
    };
  }

  function move(id: NodeId, x: number, y: number) {
    const { width, height } = nodeRect(id);
    setPositions((previous) => ({
      ...previous,
      [id]: {
        x: fitCenter(x, frame.width, width) / frame.width * 100,
        y: fitCenter(y, frame.height, height) / frame.height * 100,
      },
    }));
  }

  function startDrag(event: PointerEvent<HTMLDivElement>, id: NodeId) {
    if (event.button !== 0 || drag.current) return;
    const rect = nodeRect(id);
    drag.current = { nodeId: id, pointerId: event.pointerId, x: event.clientX - rect.x, y: event.clientY - rect.y };
    event.currentTarget.setPointerCapture(event.pointerId);
    setDragging(id);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    const state = drag.current;
    if (state?.pointerId === event.pointerId) {
      move(state.nodeId, event.clientX - state.x, event.clientY - state.y);
    }
  }

  function stopDrag(event: PointerEvent<HTMLDivElement>) {
    if (drag.current?.pointerId !== event.pointerId) return;
    drag.current = null;
    setDragging(null);
  }

  function moveWithKey(event: KeyboardEvent<HTMLDivElement>, id: NodeId) {
    const offset = keyboardOffsets[event.key];
    if (!offset || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    const rect = nodeRect(id);
    move(id, rect.x + offset.x, rect.y + offset.y);
  }

  return (
    <figure>
      <p id="ast-graph-controls" className="mb-2 text-xs text-secondary-fixed">
        Drag a node or focus it and use the arrow keys to move it.
      </p>
      <div
        ref={canvas}
        id="ast-canvas"
        className="relative w-full h-80 md:h-96 overflow-hidden border border-outline-variant/60 bg-surface-container-lowest"
      >
        <svg aria-hidden="true" className="absolute inset-0 w-full h-full pointer-events-none" viewBox={`0 0 ${frame.width} ${frame.height}`}>
          <defs>
            <pattern height="32" id="ast-grid" patternUnits="userSpaceOnUse" width="32">
              <path d="M 32 0 L 0 0 0 32" fill="none" strokeWidth="0.5" className="stroke-outline-variant/50" />
            </pattern>
            {connections.map(({ to, color }) => (
              <marker key={to} id={`ast-arrow-${to}`} viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M 0 1 L 8 5 L 0 9 z" fill={color} />
              </marker>
            ))}
          </defs>
          <rect fill="url(#ast-grid)" height="100%" width="100%" />
          {connections.map(({ from, to, color }) => {
            const source = nodeRect(from);
            const target = nodeRect(to);
            const start = edgePoint(source, target, 3);
            const end = edgePoint(target, source, 5);
            return <line key={to} x1={start.x} y1={start.y} x2={end.x} y2={end.y} stroke={color} strokeWidth="1.5" markerEnd={`url(#ast-arrow-${to})`} />;
          })}
        </svg>
        {nodeIds.map((id) => {
          const { name, label } = nodes[id];
          const { x, y } = nodeRect(id);
          const tone = id === "pool" ? "border-primary-fixed text-primary-fixed" : id === "retry" ? "border-error text-error" : "border-outline text-secondary-fixed";
          return (
            <div
              key={id}
              ref={(el) => { if (el) nodeRefs.current[id] = el; }}
              role="group"
              aria-label={`${name}, ${label}`}
              aria-describedby="ast-graph-controls"
              tabIndex={0}
              onKeyDown={(event) => moveWithKey(event, id)}
              onPointerDown={(event) => startDrag(event, id)}
              onPointerMove={moveDrag}
              onLostPointerCapture={stopDrag}
              className={`ast-node absolute max-w-[calc(100%-10px)] -translate-x-1/2 -translate-y-1/2 touch-pan-y touch-pinch-zoom select-none border bg-surface-container px-2 py-1 shadow-lg focus-visible:z-20 focus-visible:outline focus-visible:outline-primary focus-visible:outline-offset-2 ${tone} ${dragging === id ? "cursor-grabbing z-20" : "cursor-grab"}`}
              style={{ left: `${x / frame.width * 100}%`, top: `${y / frame.height * 100}%` }}
            >
              <span className="block font-label-meta text-[11px]">{label}</span>
              <code className="block text-xs text-primary font-label-code font-semibold [overflow-wrap:anywhere]">{name}</code>
            </div>
          );
        })}
      </div>
      <figcaption className="mt-4 text-sm text-secondary-fixed [overflow-wrap:anywhere]">
        <p className="font-semibold text-primary">Sample PR #892 call relationships</p>
        <ul className="mt-2 list-disc space-y-1 pl-5">
          {connections.map(({ from, to }) => (
            <li key={to}><code>{nodes[from].name}</code> calls <code>{nodes[to].name}</code>.</li>
          ))}
        </ul>
        <p className="mt-2">The changed method schedules a retry after closing the socket.</p>
        <a href="#review" className="mt-2 inline-block text-primary-fixed underline underline-offset-4">See the review example</a>
      </figcaption>
    </figure>
  );
}
