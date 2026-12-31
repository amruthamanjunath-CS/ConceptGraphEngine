import type { Transition, Variants } from "framer-motion";

/**
 * Shared GPU-accelerated motion primitives (transform & opacity only).
 */
export const EASE_OUT: [number, number, number, number] = [0.22, 1, 0.36, 1];

export const STAGGER_STEP = 0.05;

export const SPRING_SNAPPY: Transition = {
  type: "spring",
  stiffness: 420,
  damping: 32,
  mass: 0.8,
};

export const SPRING_GENTLE: Transition = {
  type: "spring",
  stiffness: 280,
  damping: 28,
  mass: 0.9,
};

export const SPRING_ACCORDION: Transition = {
  type: "spring",
  stiffness: 340,
  damping: 30,
  mass: 0.85,
};

export const staggerContainer: Variants = {
  hidden: { opacity: 0 },
  visible: {
    opacity: 1,
    transition: {
      staggerChildren: STAGGER_STEP,
      delayChildren: 0.03,
    },
  },
};

export const cascadeItem: Variants = {
  hidden: { opacity: 0, y: 12 },
  visible: {
    opacity: 1,
    y: 0,
    transition: {
      duration: 0.28,
      ease: EASE_OUT,
    },
  },
};

export const modalBackdrop: Variants = {
  hidden: { opacity: 0 },
  visible: { opacity: 1, transition: { duration: 0.18, ease: EASE_OUT } },
  exit: { opacity: 0, transition: { duration: 0.14, ease: EASE_OUT } },
};

export const modalPanel: Variants = {
  hidden: { opacity: 0, scale: 0.95, y: 10 },
  visible: { opacity: 1, scale: 1, y: 0, transition: SPRING_SNAPPY },
  exit: { opacity: 0, scale: 0.96, y: 8, transition: { duration: 0.14, ease: EASE_OUT } },
};

export const drawerRight: Variants = {
  hidden: { opacity: 0, x: 28 },
  visible: { opacity: 1, x: 0, transition: SPRING_GENTLE },
  exit: { opacity: 0, x: 28, transition: { duration: 0.18, ease: EASE_OUT } },
};

export const questionSwap: Variants = {
  initial: { opacity: 0, y: 10 },
  animate: { opacity: 1, y: 0, transition: { duration: 0.24, ease: EASE_OUT } },
  exit: { opacity: 0, y: -8, transition: { duration: 0.15, ease: EASE_OUT } },
};

export const shakeIncorrect = {
  x: [0, -8, 8, -5, 5, -2, 0],
  transition: { duration: 0.42, ease: "easeOut" as const },
};

export const checkPop = {
  scale: [0.55, 1.18, 1],
  opacity: [0, 1, 1],
  transition: { duration: 0.36, ease: EASE_OUT },
};

export const buttonTap = { scale: 0.98 };
export const cardHoverLift = { y: -2, transition: { duration: 0.18, ease: EASE_OUT } };
