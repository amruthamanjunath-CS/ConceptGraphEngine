"use client";

import { AnimatePresence, motion } from "framer-motion";
import { Moon, Sun } from "lucide-react";
import { EASE_OUT } from "@/lib/motion";
import { useTheme } from "./ThemeProvider";

interface ThemeToggleProps {
  className?: string;
}

export function ThemeToggle({ className = "" }: ThemeToggleProps) {
  const { isDark, toggleTheme } = useTheme();
  const label = isDark ? "Switch to light mode" : "Switch to dark mode";

  return (
    <motion.button
      type="button"
      whileTap={{ scale: 0.94 }}
      onClick={toggleTheme}
      aria-label={label}
      title={label}
      className={`relative inline-flex h-8 w-8 shrink-0 items-center justify-center overflow-hidden rounded-xl border border-border-subtle bg-surface text-secondary shadow-xs transition-colors hover:border-border-strong hover:bg-hover hover:text-primary focus:outline-none focus:ring-2 focus:ring-accent/40 ${className}`}
    >
      <AnimatePresence mode="wait" initial={false}>
        {isDark ? (
          <motion.span
            key="moon"
            initial={{ opacity: 0, rotate: -45, scale: 0.7 }}
            animate={{ opacity: 1, rotate: 0, scale: 1 }}
            exit={{ opacity: 0, rotate: 45, scale: 0.7 }}
            transition={{ duration: 0.18, ease: EASE_OUT }}
            className="flex items-center justify-center"
          >
            <Moon className="h-4 w-4 text-accent-text" />
          </motion.span>
        ) : (
          <motion.span
            key="sun"
            initial={{ opacity: 0, rotate: 45, scale: 0.7 }}
            animate={{ opacity: 1, rotate: 0, scale: 1 }}
            exit={{ opacity: 0, rotate: -45, scale: 0.7 }}
            transition={{ duration: 0.18, ease: EASE_OUT }}
            className="flex items-center justify-center"
          >
            <Sun className="h-4 w-4 text-amber-sem" />
          </motion.span>
        )}
      </AnimatePresence>
    </motion.button>
  );
}
