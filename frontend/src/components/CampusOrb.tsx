"use client";

import { useEffect, useRef } from "react";

type Vec = [number, number, number];

const POINT_COUNT = 820;
const FRAME_MS = 1000 / 30; // the local LLM shares this CPU: 30 fps is plenty
const GOLD = "255, 206, 64";
const BLUE = "126, 170, 255";

function fibonacciSphere(count: number): Vec[] {
  const golden = Math.PI * (3 - Math.sqrt(5));
  return Array.from({ length: count }, (_, i) => {
    const y = 1 - (i / (count - 1)) * 2;
    const r = Math.sqrt(1 - y * y);
    return [Math.cos(golden * i) * r, y, Math.sin(golden * i) * r];
  });
}

function rotate([x, y, z]: Vec, spin: number, tilt: number): Vec {
  const x1 = x * Math.cos(spin) + z * Math.sin(spin);
  const z1 = -x * Math.sin(spin) + z * Math.cos(spin);
  return [
    x1,
    y * Math.cos(tilt) - z1 * Math.sin(tilt),
    y * Math.sin(tilt) + z1 * Math.cos(tilt),
  ];
}

/** Points along a raised arc between two places on the globe. */
function arcBetween(a: Vec, b: Vec, steps = 26): Vec[] {
  const dot = Math.max(-1, Math.min(1, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]));
  const omega = Math.acos(dot) || 0.001;
  return Array.from({ length: steps + 1 }, (_, i) => {
    const s = i / steps;
    const k1 = Math.sin((1 - s) * omega) / Math.sin(omega);
    const k2 = Math.sin(s * omega) / Math.sin(omega);
    const lift = 1 + 0.28 * Math.sin(Math.PI * s);
    return [
      (a[0] * k1 + b[0] * k2) * lift,
      (a[1] * k1 + b[1] * k2) * lift,
      (a[2] * k1 + b[2] * k2) * lift,
    ];
  });
}

const POINTS = fibonacciSphere(POINT_COUNT);
const ROUTES = [
  [210, 395],
  [300, 520],
  [455, 270],
  [350, 610],
  [180, 480],
].map(([from, to]) => arcBetween(POINTS[from], POINTS[to]));
const HUBS = new Set([210, 395, 300, 520, 455, 270, 350, 610, 180, 480]);

/** The assistant's presence: a globe of light with a golden orbit. */
export function CampusOrb({
  thinking = false,
  className = "",
}: {
  thinking?: boolean;
  className?: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const thinkingRef = useRef(thinking);
  thinkingRef.current = thinking;

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;

    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const pointer = { x: 0, y: 0 };
    const eased = { x: 0, y: 0, energy: 0 };
    let width = 0;
    let height = 0;
    let frame = 0;
    let last = 0;
    let spin = 0.6;
    let clock = 0;
    let visible = true;

    const draw = () => {
      const R = Math.min(width, height) * 0.31;
      const cx = width / 2;
      const cy = height / 2;
      const { energy } = eased;
      const tilt = 0.38 + eased.y * 0.35;
      const turn = spin + eased.x * 0.5;
      ctx.clearRect(0, 0, width, height);

      const halo = ctx.createRadialGradient(cx, cy, R * 0.5, cx, cy, R * 1.6);
      halo.addColorStop(0, `rgba(52, 112, 224, ${0.42 + energy * 0.14})`);
      halo.addColorStop(0.55, "rgba(30, 75, 154, 0.2)");
      halo.addColorStop(1, "rgba(30, 75, 154, 0)");
      ctx.fillStyle = halo;
      ctx.fillRect(0, 0, width, height);

      // Orbit: split in two halves so it really passes behind the globe.
      const orbit = (front: boolean) => {
        const steps = 150;
        ctx.lineWidth = Math.max(1, R * 0.012);
        let previous: [number, number] | null = null;
        for (let i = 0; i <= steps; i += 1) {
          const angle = (i / steps) * Math.PI * 2;
          const x = Math.cos(angle) * 1.44;
          const depth = Math.sin(angle) * 1.44;
          const y = depth * 0.3;
          const lean = -0.42 + eased.x * 0.08;
          const sx = cx + (x * Math.cos(lean) - y * Math.sin(lean)) * R;
          const sy = cy + (x * Math.sin(lean) + y * Math.cos(lean)) * R;
          if (previous && depth > 0 === front) {
            const phase = (((angle / (Math.PI * 2) - clock * 0.09) * 2) % 1 + 1) % 1;
            const comet = Math.pow(phase, 7);
            ctx.strokeStyle = `rgba(${GOLD}, ${(front ? 0.34 : 0.12) + comet * (front ? 0.66 : 0.3)})`;
            ctx.beginPath();
            ctx.moveTo(previous[0], previous[1]);
            ctx.lineTo(sx, sy);
            ctx.stroke();
          }
          previous = [sx, sy];
        }
      };

      orbit(false);

      const body = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
      body.addColorStop(0, "rgba(44, 98, 196, 0.85)");
      body.addColorStop(0.7, "rgba(14, 33, 78, 0.92)");
      body.addColorStop(1, "rgba(9, 21, 52, 0.95)");
      ctx.fillStyle = body;
      ctx.beginPath();
      ctx.arc(cx, cy, R, 0, Math.PI * 2);
      ctx.fill();

      const wave = Math.sin(clock * 2.4);
      POINTS.forEach((point, index) => {
        const [x, y, z] = rotate(point, turn, tilt);
        if (z < -0.12) return;
        const depth = Math.max(0, (z + 0.12) / 1.12);
        const lit = energy * Math.exp(-Math.pow((point[1] - wave) * 4.5, 2));
        const hub = HUBS.has(index);
        const size = (0.35 + depth * 0.95 + lit * 1.1 + (hub ? 1.1 : 0)) * (R / 150 + 0.25);
        ctx.fillStyle =
          hub || lit > 0.3
            ? `rgba(${GOLD}, ${0.35 + depth * 0.65})`
            : `rgba(${BLUE}, ${0.12 + depth * 0.78})`;
        ctx.beginPath();
        ctx.arc(cx + x * R, cy + y * R, size, 0, Math.PI * 2);
        ctx.fill();
      });

      ROUTES.forEach((route, index) => {
        const head = ((clock * (0.22 + energy * 0.4) + index * 0.37) % 1.4) * route.length;
        for (let i = 1; i < route.length; i += 1) {
          const a = rotate(route[i - 1], turn, tilt);
          const b = rotate(route[i], turn, tilt);
          if (b[2] < 0) continue;
          const trail = i < head ? Math.max(0, 1 - (head - i) / 12) : 0;
          ctx.strokeStyle = `rgba(${GOLD}, ${0.1 + trail * 0.8})`;
          ctx.lineWidth = Math.max(0.6, R * 0.007);
          ctx.beginPath();
          ctx.moveTo(cx + a[0] * R, cy + a[1] * R);
          ctx.lineTo(cx + b[0] * R, cy + b[1] * R);
          ctx.stroke();
        }
      });

      orbit(true);
    };

    const tick = (now: number) => {
      frame = requestAnimationFrame(tick);
      if (!visible || now - last < FRAME_MS) return;
      const delta = Math.min(0.1, (now - last) / 1000);
      last = now;
      eased.energy += ((thinkingRef.current ? 1 : 0) - eased.energy) * 0.06;
      eased.x += (pointer.x - eased.x) * 0.06;
      eased.y += (pointer.y - eased.y) * 0.06;
      clock += delta * (1 + eased.energy * 1.3);
      spin += delta * (0.14 + eased.energy * 0.75);
      draw();
    };

    const resize = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 1.5);
      width = canvas.clientWidth;
      height = canvas.clientHeight;
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      if (width && height) draw();
    };

    const onPointer = (event: PointerEvent) => {
      pointer.x = (event.clientX / window.innerWidth) * 2 - 1;
      pointer.y = (event.clientY / window.innerHeight) * 2 - 1;
    };

    const resizer = new ResizeObserver(resize);
    resizer.observe(canvas);
    const watcher = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
    });
    watcher.observe(canvas);
    resize();
    if (!reduced) {
      window.addEventListener("pointermove", onPointer, { passive: true });
      frame = requestAnimationFrame(tick);
    }

    return () => {
      cancelAnimationFrame(frame);
      resizer.disconnect();
      watcher.disconnect();
      window.removeEventListener("pointermove", onPointer);
    };
  }, []);

  return <canvas ref={canvasRef} className={`campus-orb ${className}`} aria-hidden="true" />;
}
