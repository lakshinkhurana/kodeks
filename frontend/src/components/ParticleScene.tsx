import { useEffect, useRef } from "react";
import * as THREE from "three";

export default function ParticleScene() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const scene = new THREE.Scene();

    const camera = new THREE.PerspectiveCamera(
      50,
      window.innerWidth / window.innerHeight,
      0.1,
      100
    );

    camera.position.set(0.5, 0, 11);

    const renderer = new THREE.WebGLRenderer({
      canvas,
      antialias: true,
      alpha: true,
      powerPreference: "high-performance",
    });

    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(window.innerWidth, window.innerHeight);
    renderer.setClearColor(0x000000, 0);

    const count = 10000;

    const positions = new Float32Array(count * 3);
    const colors = new Float32Array(count * 3);

    const color = new THREE.Color();

    for (let i = 0; i < count; i++) {
      const theta = Math.random() * Math.PI * 2;
      const phi = Math.acos(2 * Math.random() - 1);

      // More particles toward the outer shell, fewer in the center.
      const radius = 3.8 * Math.pow(Math.random(), 0.32);

      const distortion =
        1 +
        Math.sin(theta * 4 + phi * 3) * 0.035 +
        (Math.random() - 0.5) * 0.05;

      positions[i * 3] =
        radius * Math.sin(phi) * Math.cos(theta) * distortion;

      positions[i * 3 + 1] =
        radius * Math.cos(phi) * distortion;

      positions[i * 3 + 2] =
        radius * Math.sin(phi) * Math.sin(theta) * distortion;

      const brightness = Math.random();

      if (brightness > 0.985) {
        color.set("#ff9d32");
      } else if (brightness > 0.92) {
        color.set("#e86b1c");
      } else {
        color.set("#a83f12");
      }

      color.multiplyScalar(
        0.28 + Math.random() * 0.52
      );

      colors[i * 3] = color.r;
      colors[i * 3 + 1] = color.g;
      colors[i * 3 + 2] = color.b;
    }

    const geometry = new THREE.BufferGeometry();

    geometry.setAttribute(
      "position",
      new THREE.BufferAttribute(positions, 3)
    );

    geometry.setAttribute(
      "color",
      new THREE.BufferAttribute(colors, 3)
    );

    const material = new THREE.PointsMaterial({
      size: 0.035,
      vertexColors: true,
      transparent: true,
      opacity: 0.62,
      depthWrite: false,
      sizeAttenuation: true,
      blending: THREE.AdditiveBlending,
    });

    const particles = new THREE.Points(
      geometry,
      material
    );

    particles.position.set(1.6, 0.05, 0);

    particles.rotation.set(
      -0.15,
      -0.35,
      0.05
    );

    scene.add(particles);

    const resize = () => {
      camera.aspect =
        window.innerWidth / window.innerHeight;

      camera.updateProjectionMatrix();

      renderer.setSize(
        window.innerWidth,
        window.innerHeight
      );
    };

    window.addEventListener("resize", resize);

    let animationFrame = 0;

    const animate = () => {
      particles.rotation.y += 0.0004;
      particles.rotation.x += 0.00004;

      renderer.render(scene, camera);

      animationFrame =
        requestAnimationFrame(animate);
    };

    animate();

    return () => {
      cancelAnimationFrame(animationFrame);
      window.removeEventListener("resize", resize);

      geometry.dispose();
      material.dispose();
      renderer.dispose();
    };
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="particle-scene"
      aria-hidden="true"
    />
  );
}
