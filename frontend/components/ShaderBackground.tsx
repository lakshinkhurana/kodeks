"use client";

import { useEffect, useRef, type FC } from "react";

const VS_SOURCE = `attribute vec2 a_position;
void main() {
  gl_Position = vec4(a_position, 0.0, 1.0);
}`;

const FS_SOURCE = `precision highp float;
uniform vec2 u_resolution;
uniform vec2 u_pointer;
uniform float u_time;

vec3 mod289(vec3 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec2 mod289(vec2 x) { return x - floor(x * (1.0 / 289.0)) * 289.0; }
vec3 permute(vec3 x) { return mod289(((x*34.0)+1.0)*x); }

float snoise(vec2 v) {
    const vec4 C = vec4(0.211324865405187,
                        0.366025403784439,
                       -0.577350269189626,
                        0.024390243902439);
    vec2 i  = floor(v + dot(v, C.yy) );
    vec2 x0 = v -   i + dot(i, C.xx);
    vec2 i1;
    i1 = (x0.x > x0.y) ? vec2(1.0, 0.0) : vec2(0.0, 1.0);
    vec4 x12 = x0.xyxy + C.xxzz;
    x12.xy -= i1;
    i = mod289(i);
    vec3 p = permute( permute( i.y + vec3(0.0, i1.y, 1.0 ))
        + i.x + vec3(0.0, i1.x, 1.0 ));
    vec3 m = max(0.5 - vec3(dot(x0,x0), dot(x12.xy,x12.xy), dot(x12.zw,x12.zw)), 0.0);
    m = m*m ;
    m = m*m ;
    vec3 x = 2.0 * fract(p * C.www) - 1.0;
    vec3 h = abs(x) - 0.5;
    vec3 ox = floor(x + 0.5);
    vec3 a0 = x - ox;
    m *= 1.79284291400159 - 0.85373472095314 * ( a0*a0 + h*h );
    vec3 g;
    g.x  = a0.x  * x0.x  + h.x  * x0.y;
    g.yz = a0.yz * x12.xz + h.yz * x12.yw;
    return 130.0 * dot(m, g);
}

void main() {
    vec2 p = (gl_FragCoord.xy - 0.5 * u_resolution.xy) / min(u_resolution.x, u_resolution.y);
    p += (u_pointer * 2.0 - 1.0) * 0.04;
    float t = u_time * 0.22;

    vec3 bgColor = vec3(0.031, 0.035, 0.051);

    float n1 = snoise(p * 1.8 + vec2(t * 0.3, t * 0.1));
    float n2 = snoise(p * 3.5 - vec2(t * 0.2, n1 * 0.5));
    
    float lines = sin(p.y * 38.0 + n1 * 5.2 + t * 1.2) * 0.5 + 0.5;
    lines = smoothstep(0.92, 0.99, lines) * 0.18;
    
    float lines2 = cos(p.x * 24.0 + p.y * 12.0 + n2 * 4.0 - t * 0.8) * 0.5 + 0.5;
    lines2 = smoothstep(0.94, 0.995, lines2) * 0.12;

    vec2 gridUV = p * 42.0;
    gridUV.y += t * 1.5;
    gridUV += vec2(n1, n2) * 2.5;
    vec2 gridCell = fract(gridUV) - 0.5;
    float dist = length(gridCell);
    float particles = smoothstep(0.18, 0.02, dist);
    
    float pDensity = snoise(p * 2.0 + vec2(t * 0.15, -t * 0.1)) * 0.5 + 0.5;
    particles *= pow(pDensity, 2.2) * 0.45;

    float vignette = 1.0 - length(p * 0.75);
    vignette = clamp(vignette, 0.2, 1.0);

    vec3 acidLime = vec3(0.81, 0.98, 0.05);
    vec3 softCyanWhite = vec3(0.72, 0.78, 0.85);

    vec3 col = bgColor;
    col += acidLime * (pow(lines, 1.5) * 0.35 + pow(lines2, 1.5) * 0.2);
    col += mix(softCyanWhite, acidLime, 0.65) * particles;
    
    float waveGlow = smoothstep(0.6, 0.0, abs(p.y - sin(p.x * 2.2 + t) * 0.25 + n1 * 0.2));
    col += acidLime * waveGlow * 0.045;

    col *= vignette;

    gl_FragColor = vec4(col, 1.0);
}`;

export const ShaderBackground: FC = () => {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const gl = canvas.getContext("webgl", { antialias: false, preserveDrawingBuffer: true });
    if (!gl) return;

    const compileShader = (type: number, source: string) => {
      const shader = gl.createShader(type);
      if (!shader) return null;
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        gl.deleteShader(shader);
        return null;
      }
      return shader;
    };

    const vs = compileShader(gl.VERTEX_SHADER, VS_SOURCE);
    const fs = compileShader(gl.FRAGMENT_SHADER, FS_SOURCE);
    if (!vs || !fs) return;

    const prog = gl.createProgram();
    const buf = gl.createBuffer();
    if (!prog || !buf) return;
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    gl.useProgram(prog);

    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]),
      gl.STATIC_DRAW
    );

    const pos = gl.getAttribLocation(prog, "a_position");
    gl.enableVertexAttribArray(pos);
    gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);

    const resolution = gl.getUniformLocation(prog, "u_resolution");
    const pointerUniform = gl.getUniformLocation(prog, "u_pointer");
    const timeUniform = gl.getUniformLocation(prog, "u_time");
    const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
    const pointer = {x:0.5,y:0.5};
    let frame = 0;
    let lastDraw = -Infinity;

    const draw = (now: number) => {
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(resolution, canvas.width, canvas.height);
      gl.uniform2f(pointerUniform, reducedMotion.matches ? 0.5 : pointer.x, reducedMotion.matches ? 0.5 : pointer.y);
      gl.uniform1f(timeUniform, reducedMotion.matches ? 1 : now / 1000);
      gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      lastDraw = now;
    };

    const animate = (now: number) => {
      if (now - lastDraw >= 32) draw(now);
      frame = requestAnimationFrame(animate);
    };

    const resize = () => {
      const scale = Math.min(1, 1080 / canvas.clientWidth, 720 / canvas.clientHeight);
      canvas.width = Math.max(1, Math.round(canvas.clientWidth * scale));
      canvas.height = Math.max(1, Math.round(canvas.clientHeight * scale));
      draw(performance.now());
    };

    const track = (event: PointerEvent) => {
      if (event.pointerType === "touch") return;
      pointer.x = event.clientX / window.innerWidth;
      pointer.y = 1 - event.clientY / window.innerHeight;
    };

    const updateMotion = () => {
      cancelAnimationFrame(frame);
      if (reducedMotion.matches) draw(performance.now());
      else frame = requestAnimationFrame(animate);
    };

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();
    updateMotion();
    window.addEventListener("pointermove", track, {passive:true});
    reducedMotion.addEventListener("change", updateMotion);

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener("pointermove", track);
      reducedMotion.removeEventListener("change", updateMotion);
      gl.deleteBuffer(buf);
      gl.deleteProgram(prog);
    };
  }, []);

  return (
    <canvas ref={canvasRef} id="kodeks-background" className="pointer-events-none fixed inset-0 -z-10 h-full w-full" aria-hidden="true" />
  );
};
