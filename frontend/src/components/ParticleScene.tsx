import { useEffect, useRef } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const warmColors = [
  new THREE.Color("#9d3e16"),
  new THREE.Color("#c5681d"),
  new THREE.Color("#d9942e"),
  new THREE.Color("#e3b151"),
  new THREE.Color("#f4cf7b"),
];

function createParticleGeometry(count: number) {
  const positions = new Float32Array(count * 3);
  const colors = new Float32Array(count * 3);
  const color = new THREE.Color();

  for (let index = 0; index < count; index += 1) {
    const theta = Math.random() * Math.PI * 2;
    const phi = Math.acos(2 * Math.random() - 1);
    const cloudDepth = Math.pow(Math.random(), 0.62);
    const organicRadius = 3.15 + (Math.random() - 0.5) * 0.62 + cloudDepth * 1.05;
    const clusterWarp = 1 + Math.sin(theta * 3.0 + phi * 2.0) * 0.09;
    const radius = organicRadius * clusterWarp;
    const offset = index * 3;

    positions[offset] = radius * Math.sin(phi) * Math.cos(theta);
    positions[offset + 1] = radius * Math.cos(phi);
    positions[offset + 2] = radius * Math.sin(phi) * Math.sin(theta);

    const colorIndex = Math.min(
      warmColors.length - 1,
      Math.floor(Math.pow(Math.random(), 1.85) * warmColors.length),
    );
    color.copy(warmColors[colorIndex]);
    const brightness = 0.72 + Math.random() * 0.42;
    color.multiplyScalar(brightness);
    colors[offset] = color.r;
    colors[offset + 1] = color.g;
    colors[offset + 2] = color.b;
  }

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
  geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  return geometry;
}

export default function ParticleScene() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const compactViewport = window.matchMedia("(max-width: 767px)");
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 100);
    camera.position.set(0.7, -0.15, 10.2);

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true, powerPreference: "high-performance" });
    } catch {
      return undefined;
    }

    renderer.setClearColor(0x080808, 1);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, compactViewport.matches ? 1.25 : 1.75));

    const geometry = createParticleGeometry(compactViewport.matches ? 4200 : 10000);
    const material = new THREE.PointsMaterial({
      size: compactViewport.matches ? 0.07 : 0.09,
      transparent: true,
      opacity: 0.82,
      depthWrite: false,
      vertexColors: true,
      sizeAttenuation: true,
      blending: THREE.AdditiveBlending,
    });
    const particles = new THREE.Points(geometry, material);
    particles.position.set(1.05, 0.05, 0);
    particles.rotation.set(-0.16, -0.46, 0.08);
    scene.add(particles);

    const controls = new OrbitControls(camera, canvas);
    controls.enableDamping = true;
    controls.dampingFactor = 0.045;
    controls.enableZoom = false;
    controls.enablePan = false;
    controls.minPolarAngle = Math.PI * 0.39;
    controls.maxPolarAngle = Math.PI * 0.61;
    controls.minAzimuthAngle = -0.3;
    controls.maxAzimuthAngle = 0.3;

    const resize = () => {
      const { innerWidth, innerHeight } = window;
      camera.aspect = innerWidth / innerHeight;
      camera.updateProjectionMatrix();
      renderer.setSize(innerWidth, innerHeight, false);
    };
    resize();

    let isDragging = false;
    const isInteractiveTarget = (target: EventTarget | null) =>
      target instanceof Element && Boolean(target.closest("a, button, input, textarea, select, [role='button']"));
    const forwardToControls = (event: PointerEvent) => {
      canvas.dispatchEvent(new PointerEvent(event.type, {
        button: event.button,
        buttons: event.buttons,
        clientX: event.clientX,
        clientY: event.clientY,
        pointerId: event.pointerId,
        pointerType: event.pointerType,
      }));
    };
    const handlePointerDown = (event: PointerEvent) => {
      if (event.pointerType !== "mouse" || isInteractiveTarget(event.target)) return;
      isDragging = true;
      forwardToControls(event);
    };
    const handlePointerMove = (event: PointerEvent) => {
      if (!isDragging || event.pointerType !== "mouse") return;
      forwardToControls(event);
    };
    const stopDragging = (event: PointerEvent) => {
      if (isDragging) forwardToControls(event);
      isDragging = false;
    };

    window.addEventListener("resize", resize);
    window.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("pointermove", handlePointerMove);
    window.addEventListener("pointerup", stopDragging);
    window.addEventListener("pointercancel", stopDragging);

    let frameId = 0;
    const render = () => {
      if (!reducedMotion.matches && !isDragging) {
        particles.rotation.y += 0.00034;
        particles.rotation.x += 0.00006;
      }
      controls.update();
      renderer.render(scene, camera);
      frameId = window.requestAnimationFrame(render);
    };
    render();

    return () => {
      window.cancelAnimationFrame(frameId);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("pointermove", handlePointerMove);
      window.removeEventListener("pointerup", stopDragging);
      window.removeEventListener("pointercancel", stopDragging);
      controls.dispose();
      geometry.dispose();
      material.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
    };
  }, []);

  return <canvas ref={canvasRef} className="particle-scene" aria-hidden="true" />;
}
