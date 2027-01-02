"use client";

import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { useEffect, useState } from "react";
import { OrbitalCore } from "@/components/OrbitalCore";
import { EASE_OUT } from "@/lib/motion";

/** Threshold before displaying the reassuring slow-load subtitle (e.g., cold start wake-up). */
export const SLOW_LOAD_NOTICE_MS = 4000;

/** Default primary loading message shown beneath the orbital animation. */
export const DEFAULT_LOADING_MESSAGE = "Loading your workspace...";

/** Default reassuring message shown after `SLOW_LOAD_NOTICE_MS` elapses. */
export const DEFAULT_SLOW_LOAD_MESSAGE =
  "Waking up the server — almost there...";

const STATUS_TRANSITION_DURATION_S = 0.28;
const STATUS_SLIDE_OFFSET_PX = 4;

const VARIANT_CLASSES = {
  page: "min-h-[100dvh] w-full",
  area: "h-full min-h-[60dvh] w-full",
} as const;

const DOT_GRID_STYLE = {
  backgroundImage: "radial-gradient(var(--canvas-dot) 1px, transparent 1px)",
  backgroundSize: "24px 24px",
} as const;

export interface OrbitalLoaderProps {
  /** Short, calm status line displayed below the orbital animation. */
  message?: string;
  /** Reassuring message swapped in if loading exceeds `slowNoticeAfterMs`. */
  slowMessage?: string;
  /** Elapsed milliseconds before switching to `slowMessage`. */
  slowNoticeAfterMs?: number;
  /** `page` fills the viewport; `area` fills the active workspace/graph container. */
  variant?: keyof typeof VARIANT_CLASSES;
  /** Size passed through to `OrbitalCore`. */
  size?: "sm" | "md" | "lg";
  /** Render the subtle dot-grid backdrop matching the canvas. */
  showGrid?: boolean;
  className?: string;
}

export function OrbitalLoader({
  message = DEFAULT_LOADING_MESSAGE,
  slowMessage = DEFAULT_SLOW_LOAD_MESSAGE,
  slowNoticeAfterMs = SLOW_LOAD_NOTICE_MS,
  variant = "area",
  size = "md",
  showGrid = true,
  className = "",
}: OrbitalLoaderProps) {
  const prefersReducedMotion = useReducedMotion();
  const [isSlowLoad, setIsSlowLoad] = useState(false);

  useEffect(() => {
    setIsSlowLoad(false);
    if (slowNoticeAfterMs <= 0) {
      setIsSlowLoad(true);
      return;
    }
    const timer = window.setTimeout(() => {
      setIsSlowLoad(true);
    }, slowNoticeAfterMs);
    return () => {
      window.clearTimeout(timer);
    };
  }, [message, slowNoticeAfterMs]);

  const activeText = isSlowLoad ? slowMessage : message;
  const textKey = isSlowLoad ? "slow" : "initial";

  return (
    <div
      role="status"
      aria-live="polite"
      aria-busy="true"
      className={`relative flex max-w-full flex-col items-center justify-center gap-5 overflow-hidden bg-canvas px-4 py-8 text-center ${VARIANT_CLASSES[variant]} ${className}`}
      style={showGrid ? DOT_GRID_STYLE : undefined}
    >
      <OrbitalCore size={size} />

      <div className="flex min-h-[3rem] w-full max-w-xs items-start justify-center">
        <AnimatePresence mode="wait" initial={false}>
          <motion.p
            key={textKey}
            initial={
              prefersReducedMotion
                ? { opacity: 0 }
                : { opacity: 0, y: STATUS_SLIDE_OFFSET_PX }
            }
            animate={{ opacity: 1, y: 0 }}
            exit={
              prefersReducedMotion
                ? { opacity: 0 }
                : { opacity: 0, y: -STATUS_SLIDE_OFFSET_PX }
            }
            transition={
              prefersReducedMotion
                ? { duration: 0 }
                : { duration: STATUS_TRANSITION_DURATION_S, ease: EASE_OUT }
            }
            className={
              isSlowLoad
                ? "text-sm font-medium leading-relaxed text-muted"
                : "text-sm font-medium leading-relaxed text-secondary"
            }
          >
            {activeText}
          </motion.p>
        </AnimatePresence>
      </div>
    </div>
  );
}
