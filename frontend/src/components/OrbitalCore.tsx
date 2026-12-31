"use client";

import { motion, useReducedMotion } from "framer-motion";
import { FileText, Lightbulb, Network } from "lucide-react";
import { EASE_OUT } from "@/lib/motion";

interface OrbitalCoreProps {
  /** Compact sizes for headers/auth vs. full hero for empty workspace states. */
  size?: "sm" | "md" | "lg";
  /** Focus Mode: smoothly pause rotations and dim opacity so reading stays distraction-free. */
  paused?: boolean;
  className?: string;
}

const SIZE_MAP = {
  sm: { box: "h-28 w-28", icon: "h-3.5 w-3.5", chip: "h-7 w-7", core: "h-10 w-10" },
  md: { box: "h-40 w-40", icon: "h-4 w-4", chip: "h-8 w-8", core: "h-14 w-14" },
  lg: { box: "h-52 w-52", icon: "h-4 w-4", chip: "h-9 w-9", core: "h-16 w-16" },
} as const;

export function OrbitalCore({
  size = "md",
  paused = false,
  className = "",
}: OrbitalCoreProps) {
  const prefersReducedMotion = useReducedMotion();
  const isPaused = paused || Boolean(prefersReducedMotion);
  const dims = SIZE_MAP[size];

  return (
    <motion.div
      initial={false}
      animate={{
        opacity: paused ? 0.16 : 1,
        scale: paused ? 0.92 : 1,
      }}
      transition={{ duration: 0.45, ease: EASE_OUT }}
      aria-hidden="true"
      className={`pointer-events-none relative flex shrink-0 select-none items-center justify-center ${dims.box} ${className}`}
    >
      {/* Ambient Indigo/Blue Radial Halo */}
      <div
        className="absolute inset-2 rounded-full blur-2xl"
        style={{
          background:
            "radial-gradient(circle, var(--orbital-glow) 0%, rgba(59, 130, 246, 0.08) 52%, transparent 78%)",
        }}
      />

      {/* Outer Slowly Revolving Orbital Ring */}
      <div
        className={`orbital-ring-cw absolute inset-0 rounded-full border ${
          isPaused ? "orbital-paused" : ""
        }`}
        style={{ borderColor: "var(--orbital-ring)" }}
      >
        <span
          className="absolute -top-1 left-1/2 h-2 w-2 -translate-x-1/2 rounded-full bg-accent shadow-sm"
        />
      </div>

      {/* Tilted Inner Counter-Revolving Ring (SVG for crisp elliptical geometry) */}
      <div
        className={`orbital-ring-ccw absolute inset-3 ${isPaused ? "orbital-paused" : ""}`}
      >
        <svg viewBox="0 0 120 120" className="h-full w-full overflow-visible">
          <ellipse
            cx="60"
            cy="60"
            rx="54"
            ry="24"
            transform="rotate(-28 60 60)"
            fill="none"
            stroke="var(--orbital-ring)"
            strokeWidth="1"
            strokeDasharray="4 4"
          />
          <ellipse
            cx="60"
            cy="60"
            rx="50"
            ry="22"
            transform="rotate(36 60 60)"
            fill="none"
            stroke="var(--accent-border)"
            strokeWidth="1"
          />
        </svg>
      </div>

      {/* Glowing Abstract Neural-Node Core */}
      <div
        className={`relative z-10 flex items-center justify-center rounded-2xl border border-accent-border bg-surface/90 shadow-lg backdrop-blur-md ${dims.core}`}
        style={{
          boxShadow: "0 0 32px -4px var(--orbital-glow), var(--shadow-card)",
        }}
      >
        <svg viewBox="0 0 48 48" className="h-full w-full p-2">
          <g stroke="var(--accent)" strokeWidth="1.6" strokeOpacity="0.65">
            <line x1="24" y1="11" x2="12" y2="29" />
            <line x1="24" y1="11" x2="36" y2="29" />
            <line x1="12" y1="29" x2="24" y2="38" />
            <line x1="36" y1="29" x2="24" y2="38" />
            <line x1="12" y1="29" x2="36" y2="29" strokeOpacity="0.38" />
          </g>
          <circle cx="24" cy="11" r="4" fill="var(--accent)" />
          <circle cx="12" cy="29" r="3.4" fill="#3B82F6" />
          <circle cx="36" cy="29" r="3.4" fill="#6366F1" />
          <circle cx="24" cy="38" r="3.2" fill="var(--mastered-bar)" />
        </svg>
      </div>

      {/* Frosted-Glass Floating Icons (Document, Lightbulb, Graph Node) */}
      <div
        className={`orbital-bob absolute left-[4%] top-[18%] z-20 flex items-center justify-center rounded-xl border shadow-sm backdrop-blur-md ${dims.chip} ${
          isPaused ? "orbital-paused" : ""
        }`}
        style={{
          backgroundColor: "var(--glass-bg)",
          borderColor: "var(--glass-border)",
          animationDelay: "0s",
        }}
      >
        <FileText className={`${dims.icon} text-accent-text`} />
      </div>

      <div
        className={`orbital-bob absolute right-[2%] top-[24%] z-20 flex items-center justify-center rounded-xl border shadow-sm backdrop-blur-md ${dims.chip} ${
          isPaused ? "orbital-paused" : ""
        }`}
        style={{
          backgroundColor: "var(--glass-bg)",
          borderColor: "var(--glass-border)",
          animationDelay: "-1.5s",
        }}
      >
        <Lightbulb className={`${dims.icon} text-amber-sem`} />
      </div>

      <div
        className={`orbital-bob absolute bottom-[6%] left-[24%] z-20 flex items-center justify-center rounded-xl border shadow-sm backdrop-blur-md ${dims.chip} ${
          isPaused ? "orbital-paused" : ""
        }`}
        style={{
          backgroundColor: "var(--glass-bg)",
          borderColor: "var(--glass-border)",
          animationDelay: "-3s",
        }}
      >
        <Network className={`${dims.icon} text-mastered`} />
      </div>
    </motion.div>
  );
}
