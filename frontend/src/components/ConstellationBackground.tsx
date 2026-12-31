"use client";

interface ConstellationBackgroundProps {
  /** Smoothly fades the background down to opacity 0.25 for Focus Study mode. */
  dimmed?: boolean;
  className?: string;
}

// Deterministic star coordinates (purely decorative, zero runtime randomness / zero hydration mismatch).
const DARK_STARS_NEAR: ReadonlyArray<{
  cx: number;
  cy: number;
  r: number;
  twinkle: "constellation-twinkle-a" | "constellation-twinkle-b" | "constellation-twinkle-c";
  delay: string;
}> = [
  { cx: 6, cy: 14, r: 1.4, twinkle: "constellation-twinkle-a", delay: "0s" },
  { cx: 18, cy: 8, r: 1.0, twinkle: "constellation-twinkle-b", delay: "1.4s" },
  { cx: 29, cy: 24, r: 1.5, twinkle: "constellation-twinkle-c", delay: "0.6s" },
  { cx: 41, cy: 11, r: 1.1, twinkle: "constellation-twinkle-a", delay: "2.3s" },
  { cx: 54, cy: 20, r: 1.3, twinkle: "constellation-twinkle-b", delay: "0.8s" },
  { cx: 67, cy: 9, r: 1.6, twinkle: "constellation-twinkle-a", delay: "3.1s" },
  { cx: 79, cy: 17, r: 1.1, twinkle: "constellation-twinkle-c", delay: "1.9s" },
  { cx: 92, cy: 12, r: 1.4, twinkle: "constellation-twinkle-b", delay: "2.7s" },
  { cx: 11, cy: 42, r: 1.2, twinkle: "constellation-twinkle-c", delay: "1.2s" },
  { cx: 24, cy: 56, r: 1.5, twinkle: "constellation-twinkle-a", delay: "2.9s" },
  { cx: 36, cy: 48, r: 1.0, twinkle: "constellation-twinkle-b", delay: "0.3s" },
  { cx: 58, cy: 44, r: 1.2, twinkle: "constellation-twinkle-c", delay: "3.6s" },
  { cx: 74, cy: 52, r: 1.4, twinkle: "constellation-twinkle-a", delay: "1.5s" },
  { cx: 88, cy: 39, r: 1.1, twinkle: "constellation-twinkle-b", delay: "2.1s" },
  { cx: 15, cy: 78, r: 1.3, twinkle: "constellation-twinkle-a", delay: "0.9s" },
  { cx: 31, cy: 86, r: 1.1, twinkle: "constellation-twinkle-c", delay: "2.5s" },
  { cx: 47, cy: 74, r: 1.5, twinkle: "constellation-twinkle-b", delay: "1.7s" },
  { cx: 63, cy: 88, r: 1.0, twinkle: "constellation-twinkle-a", delay: "3.4s" },
  { cx: 77, cy: 79, r: 1.3, twinkle: "constellation-twinkle-c", delay: "0.4s" },
  { cx: 91, cy: 72, r: 1.5, twinkle: "constellation-twinkle-b", delay: "2.8s" },
  { cx: 4, cy: 64, r: 1.0, twinkle: "constellation-twinkle-b", delay: "1.8s" },
  { cx: 96, cy: 56, r: 1.2, twinkle: "constellation-twinkle-a", delay: "0.5s" },
];

const DARK_STARS_FAR: ReadonlyArray<{
  cx: number;
  cy: number;
  r: number;
  twinkle: "constellation-twinkle-a" | "constellation-twinkle-b" | "constellation-twinkle-c";
  delay: string;
}> = [
  { cx: 13, cy: 27, r: 0.85, twinkle: "constellation-twinkle-b", delay: "0.5s" },
  { cx: 22, cy: 19, r: 0.75, twinkle: "constellation-twinkle-c", delay: "2.0s" },
  { cx: 33, cy: 7, r: 0.9, twinkle: "constellation-twinkle-a", delay: "1.1s" },
  { cx: 48, cy: 28, r: 0.8, twinkle: "constellation-twinkle-b", delay: "3.2s" },
  { cx: 61, cy: 15, r: 0.75, twinkle: "constellation-twinkle-c", delay: "0.9s" },
  { cx: 72, cy: 29, r: 0.85, twinkle: "constellation-twinkle-a", delay: "2.4s" },
  { cx: 84, cy: 8, r: 0.8, twinkle: "constellation-twinkle-b", delay: "1.6s" },
  { cx: 8, cy: 51, r: 0.75, twinkle: "constellation-twinkle-c", delay: "2.8s" },
  { cx: 19, cy: 66, r: 0.9, twinkle: "constellation-twinkle-a", delay: "0.2s" },
  { cx: 43, cy: 61, r: 0.75, twinkle: "constellation-twinkle-b", delay: "1.9s" },
  { cx: 52, cy: 55, r: 0.85, twinkle: "constellation-twinkle-c", delay: "3.5s" },
  { cx: 69, cy: 64, r: 0.8, twinkle: "constellation-twinkle-a", delay: "0.7s" },
  { cx: 82, cy: 48, r: 0.75, twinkle: "constellation-twinkle-b", delay: "2.6s" },
  { cx: 94, cy: 29, r: 0.9, twinkle: "constellation-twinkle-c", delay: "1.3s" },
  { cx: 9, cy: 89, r: 0.8, twinkle: "constellation-twinkle-b", delay: "3.0s" },
  { cx: 26, cy: 74, r: 0.75, twinkle: "constellation-twinkle-a", delay: "1.7s" },
  { cx: 39, cy: 93, r: 0.85, twinkle: "constellation-twinkle-c", delay: "0.4s" },
  { cx: 56, cy: 81, r: 0.8, twinkle: "constellation-twinkle-b", delay: "2.2s" },
  { cx: 85, cy: 91, r: 0.85, twinkle: "constellation-twinkle-a", delay: "3.7s" },
  { cx: 95, cy: 85, r: 0.75, twinkle: "constellation-twinkle-c", delay: "1.0s" },
];

// Subtle Daylight Observatory star-chart sparkle points (4-point astrolabe glints + tiny dots).
const LIGHT_SPARKLES: ReadonlyArray<{
  x: number;
  y: number;
  size: number;
  twinkle: "constellation-twinkle-a" | "constellation-twinkle-b" | "constellation-twinkle-c";
  delay: string;
}> = [
  { x: 14, y: 18, size: 7, twinkle: "constellation-twinkle-a", delay: "0.4s" },
  { x: 34, y: 12, size: 5.5, twinkle: "constellation-twinkle-c", delay: "2.1s" },
  { x: 68, y: 16, size: 7.5, twinkle: "constellation-twinkle-b", delay: "1.0s" },
  { x: 87, y: 24, size: 5.5, twinkle: "constellation-twinkle-a", delay: "3.0s" },
  { x: 22, y: 69, size: 6.5, twinkle: "constellation-twinkle-b", delay: "1.8s" },
  { x: 52, y: 82, size: 5.5, twinkle: "constellation-twinkle-c", delay: "0.7s" },
  { x: 78, y: 74, size: 7, twinkle: "constellation-twinkle-a", delay: "2.5s" },
  { x: 90, y: 60, size: 5, twinkle: "constellation-twinkle-b", delay: "3.4s" },
];

const LIGHT_CHART_DOTS: ReadonlyArray<{
  cx: number;
  cy: number;
  r: number;
  twinkle: "constellation-twinkle-a" | "constellation-twinkle-b" | "constellation-twinkle-c";
  delay: string;
}> = [
  { cx: 8, cy: 36, r: 1.5, twinkle: "constellation-twinkle-b", delay: "0.6s" },
  { cx: 26, cy: 28, r: 1.2, twinkle: "constellation-twinkle-a", delay: "1.9s" },
  { cx: 44, cy: 22, r: 1.4, twinkle: "constellation-twinkle-c", delay: "2.8s" },
  { cx: 61, cy: 31, r: 1.1, twinkle: "constellation-twinkle-b", delay: "0.3s" },
  { cx: 81, cy: 39, r: 1.4, twinkle: "constellation-twinkle-a", delay: "1.5s" },
  { cx: 16, cy: 55, r: 1.2, twinkle: "constellation-twinkle-c", delay: "3.2s" },
  { cx: 38, cy: 62, r: 1.3, twinkle: "constellation-twinkle-b", delay: "2.2s" },
  { cx: 59, cy: 58, r: 1.5, twinkle: "constellation-twinkle-a", delay: "1.1s" },
  { cx: 74, cy: 51, r: 1.1, twinkle: "constellation-twinkle-c", delay: "0.8s" },
  { cx: 12, cy: 84, r: 1.4, twinkle: "constellation-twinkle-a", delay: "2.7s" },
  { cx: 35, cy: 88, r: 1.2, twinkle: "constellation-twinkle-b", delay: "1.3s" },
  { cx: 66, cy: 86, r: 1.3, twinkle: "constellation-twinkle-c", delay: "3.5s" },
  { cx: 92, cy: 81, r: 1.2, twinkle: "constellation-twinkle-a", delay: "0.2s" },
];

export function ConstellationBackground({
  dimmed = false,
  className = "",
}: ConstellationBackgroundProps) {
  return (
    <div
      aria-hidden="true"
      className={`constellation-bg pointer-events-none absolute inset-0 z-0 overflow-hidden select-none ${
        dimmed ? "constellation-bg--dimmed" : ""
      } ${className}`}
      style={{
        pointerEvents: "none",
        isolation: "isolate",
        contain: "paint",
        transform: "translateZ(0)",
      }}
    >
      {/* Ultra-soft drifting nebula / atmospheric washes (CSS transform only, 24s–32s) */}
      <div
        className="constellation-nebula-indigo constellation-drift-a absolute -left-[12%] -top-[16%] h-[58vw] max-h-[760px] w-[58vw] max-w-[760px] rounded-full blur-3xl"
      />
      <div
        className="constellation-nebula-cyan constellation-drift-b absolute -bottom-[18%] -right-[10%] h-[54vw] max-h-[720px] w-[54vw] max-w-[720px] rounded-full blur-3xl"
      />
      <div
        className="constellation-nebula-indigo constellation-drift-c absolute left-[38%] top-[28%] h-[36vw] max-h-[480px] w-[36vw] max-w-[480px] rounded-full opacity-75 blur-3xl"
      />

      {/* Slowly rotating celestial / astrolabe orbital chart arcs (90s linear infinite) */}
      <div className="absolute inset-0 flex items-center justify-center">
        <svg
          viewBox="0 0 1200 1200"
          className="h-[135vmax] w-[135vmax] shrink-0"
          fill="none"
          preserveAspectRatio="xMidYMid slice"
        >
          <g className="constellation-orbit-cw">
            <circle
              cx="600"
              cy="600"
              r="320"
              stroke="var(--constellation-arc)"
              strokeWidth="1"
              strokeDasharray="6 14"
            />
            <circle
              cx="600"
              cy="600"
              r="470"
              stroke="var(--constellation-arc)"
              strokeWidth="1"
              strokeDasharray="180 42 12 42"
            />
            <circle cx="920" cy="600" r="2.5" fill="var(--constellation-arc)" />
            <circle cx="280" cy="600" r="2" fill="var(--constellation-arc)" />
          </g>
          <g className="constellation-orbit-ccw">
            <circle
              cx="600"
              cy="600"
              r="560"
              stroke="var(--constellation-arc)"
              strokeWidth="1"
              strokeDasharray="240 60 8 60"
            />
            <path
              d="M600 40 L600 72 M600 1128 L600 1160 M40 600 L72 600 M1128 600 L1160 600"
              stroke="var(--constellation-arc)"
              strokeWidth="1"
            />
            {/* Faint light-mode observatory crosshairs */}
            <circle
              cx="600"
              cy="600"
              r="210"
              stroke="var(--constellation-arc)"
              strokeWidth="0.9"
              strokeDasharray="3 18"
            />
          </g>
        </svg>
      </div>

      {/* Enlarged OrbitalCore signature ring echo (outer solid ring + satellite dot + tilted dashed/solid ellipses, subtle low opacity, no floating icons) */}
      <div className="absolute inset-0 flex items-center justify-center opacity-[0.05] dark:opacity-[0.045]">
        <div className="relative h-[min(86vmin,920px)] w-[min(86vmin,920px)] shrink-0">
          {/* Outer slowly revolving solid circular ring + single delicate orbiting star dot (72s CW) */}
          <div
            className="constellation-orbital-echo-cw absolute inset-0 rounded-full border"
            style={{ borderColor: "var(--accent)" }}
          >
            <span
              className="absolute -top-[3px] left-1/2 h-1.5 w-1.5 -translate-x-1/2 rounded-full bg-accent"
            />
          </div>

          {/* Tilted inner counter-revolving dashed & solid ellipses matching OrbitalCore (88s CCW) */}
          <div className="constellation-orbital-echo-ccw absolute inset-[6%]">
            <svg viewBox="0 0 120 120" className="h-full w-full overflow-visible" fill="none">
              <ellipse
                cx="60"
                cy="60"
                rx="54"
                ry="24"
                transform="rotate(-28 60 60)"
                stroke="var(--accent)"
                strokeWidth="1"
                strokeDasharray="4 4"
                vectorEffect="non-scaling-stroke"
              />
              <ellipse
                cx="60"
                cy="60"
                rx="50"
                ry="22"
                transform="rotate(36 60 60)"
                stroke="var(--accent)"
                strokeWidth="1"
                vectorEffect="non-scaling-stroke"
              />
            </svg>
          </div>
        </div>
      </div>

      {/* DARK MODE — Two subtle micro-star layers + razor-thin diagonal shooting star */}
      <div className="hidden h-full w-full dark:block">
        {/* Far micro-stars (crisp ~1–1.4px) */}
        <svg
          className="absolute inset-0 h-full w-full"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="xMidYMid slice"
          fill="none"
        >
          {DARK_STARS_FAR.map((s, idx) => (
            <circle
              key={`far-${idx}`}
              cx={s.cx * 10}
              cy={s.cy * 10}
              r={s.r * 1.05}
              fill="#CBD5E1"
              className={s.twinkle}
              style={{ animationDelay: s.delay }}
            />
          ))}
        </svg>

        {/* Near micro-stars (crisp delicate stars) */}
        <svg
          className="absolute inset-0 h-full w-full"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="xMidYMid slice"
          fill="none"
        >
          {DARK_STARS_NEAR.map((s, idx) => (
            <circle
              key={`near-${idx}`}
              cx={s.cx * 10}
              cy={s.cy * 10}
              r={s.r * 1.25}
              fill={idx % 3 === 0 ? "#E0E7FF" : idx % 5 === 0 ? "#BAE6FD" : "#F1F5F9"}
              className={s.twinkle}
              style={{ animationDelay: s.delay }}
            />
          ))}
        </svg>

        {/* Single ultra-faint diagonal shooting star streak crossing every ~16s */}
        <div
          className="constellation-shooting-star absolute left-[6%] top-[10%] h-[1px] w-[140px]"
          style={{
            background:
              "linear-gradient(90deg, rgba(224,231,255,0) 0%, rgba(165,180,252,0.55) 68%, rgba(255,255,255,0.85) 100%)",
            boxShadow: "0 0 6px rgba(129,140,248,0.45)",
          }}
        />
      </div>

      {/* LIGHT MODE — Subtle observatory star-chart dots & 4-point sparkles */}
      <div className="block h-full w-full dark:hidden">
        <svg
          className="absolute inset-0 h-full w-full"
          viewBox="0 0 1000 1000"
          preserveAspectRatio="xMidYMid slice"
          fill="none"
        >
          {/* Faint geometric star-chart connector hints */}
          <path
            d="M140 180 L260 280 L340 120 M680 160 L870 240 L810 390 M220 690 L380 620 L520 820 M780 740 L900 600"
            stroke="rgba(79, 70, 229, 0.065)"
            strokeWidth="0.9"
            strokeDasharray="3 6"
          />

          {LIGHT_CHART_DOTS.map((d, idx) => (
            <circle
              key={`ld-${idx}`}
              cx={d.cx * 10}
              cy={d.cy * 10}
              r={d.r * 1.4}
              fill={idx % 2 === 0 ? "rgba(79, 70, 229, 0.28)" : "rgba(14, 165, 233, 0.28)"}
              className={d.twinkle}
              style={{ animationDelay: d.delay }}
            />
          ))}

          {LIGHT_SPARKLES.map((sp, idx) => {
            const x = sp.x * 10;
            const y = sp.y * 10;
            const s = sp.size;
            const c = s * 0.24;
            return (
              <path
                key={`ls-${idx}`}
                d={`M${x} ${y - s} Q${x + c} ${y - c} ${x + s} ${y} Q${x + c} ${y + c} ${x} ${y + s} Q${x - c} ${y + c} ${x - s} ${y} Q${x - c} ${y - c} ${x} ${y - s} Z`}
                fill={idx % 2 === 0 ? "rgba(79, 70, 229, 0.34)" : "rgba(14, 165, 233, 0.32)"}
                className={sp.twinkle}
                style={{ animationDelay: sp.delay }}
              />
            );
          })}
        </svg>
      </div>
    </div>
  );
}
