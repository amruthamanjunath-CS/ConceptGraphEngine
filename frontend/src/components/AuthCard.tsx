"use client";

import { motion } from "framer-motion";
import type { ReactNode } from "react";
import { EASE_OUT } from "@/lib/motion";
import { OrbitalCore } from "./OrbitalCore";
import { ThemeToggle } from "./ThemeToggle";

interface AuthCardProps {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer: ReactNode;
}

export function AuthCard({ title, subtitle, children, footer }: AuthCardProps) {
  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden bg-canvas px-4 py-12 text-primary">
      {/* Subtle Ambient Corner Theme Toggle */}
      <div className="absolute right-5 top-5 z-20">
        <ThemeToggle />
      </div>

      {/* Subtle architectural background dot grid */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0 opacity-60"
        style={{
          backgroundImage: "radial-gradient(var(--canvas-dot) 1px, transparent 1px)",
          backgroundSize: "24px 24px",
        }}
      />

      <motion.div
        initial={{ opacity: 0, y: 14 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.34, ease: EASE_OUT }}
        className="relative z-10 w-full max-w-md space-y-5"
      >
        <div className="flex flex-col items-center gap-2 text-center">
          <OrbitalCore size="sm" />
          <div>
            <p className="text-xs font-semibold uppercase tracking-wider text-accent-text">
              Adaptive Concept-Graph Engine
            </p>
            <h1 className="mt-1 text-2xl font-semibold tracking-tight text-primary">
              {title}
            </h1>
            <p className="mt-1 text-sm text-muted">{subtitle}</p>
          </div>
        </div>

        <div
          className="rounded-2xl border border-border-subtle bg-surface/95 p-6 backdrop-blur-md"
          style={{ boxShadow: "var(--shadow-elevated)" }}
        >
          {children}
        </div>

        <div className="text-center text-sm text-muted">{footer}</div>
      </motion.div>
    </div>
  );
}
