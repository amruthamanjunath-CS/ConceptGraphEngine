"use client";

import { useEffect, useRef } from "react";

const DEFAULT_STATE_KEY = "cgeOverlay";

interface OverlayEntry {
  stateKey: string;
  onClose: () => void;
  closedByPop: boolean;
}

interface PushedEntry {
  stateKey: string;
  href: string;
}

const overlayStack: OverlayEntry[] = [];
const pushedEntries: PushedEntry[] = [];
let ignorePopCount = 0;
let flushScheduled = false;
let listenerAttached = false;

function getPlainHistoryState(): Record<string, unknown> {
  if (typeof window === "undefined") {
    return {};
  }
  const state: unknown = window.history.state;
  if (state !== null && typeof state === "object" && !Array.isArray(state)) {
    return state as Record<string, unknown>;
  }
  return {};
}

function handlePopState(): void {
  if (ignorePopCount > 0) {
    ignorePopCount -= 1;
    return;
  }

  const top = overlayStack.pop();
  if (!top) {
    return;
  }

  if (pushedEntries.length > 0) {
    pushedEntries.pop();
  }

  top.closedByPop = true;
  top.onClose();
}

function ensurePopStateListener(): void {
  if (listenerAttached || typeof window === "undefined") {
    return;
  }
  window.addEventListener("popstate", handlePopState);
  listenerAttached = true;
}

function flushHistory(): void {
  flushScheduled = false;
  if (typeof window === "undefined") {
    return;
  }

  const delta = overlayStack.length - pushedEntries.length;

  if (delta > 0) {
    for (let i = pushedEntries.length; i < overlayStack.length; i += 1) {
      const entry = overlayStack[i];
      const nextState = {
        ...getPlainHistoryState(),
        [entry.stateKey]: true,
      };
      window.history.pushState(nextState, "");
      pushedEntries.push({
        stateKey: entry.stateKey,
        href: window.location.href,
      });
    }
    return;
  }

  if (delta === 0) {
    if (overlayStack.length > 0 && pushedEntries.length > 0) {
      const topOverlay = overlayStack[overlayStack.length - 1];
      const topPushed = pushedEntries[pushedEntries.length - 1];
      if (topOverlay.stateKey !== topPushed.stateKey) {
        const nextState = {
          ...getPlainHistoryState(),
          [topOverlay.stateKey]: true,
        };
        window.history.replaceState(nextState, "");
        topPushed.stateKey = topOverlay.stateKey;
      }
    }
    return;
  }

  // delta < 0: one or more overlays were closed via UI instead of Back.
  const popCount = -delta;
  const popped = pushedEntries.splice(pushedEntries.length - popCount, popCount);
  const currentHref = window.location.href;

  // Only pop synthetic entries if we are still on the same URL where they were pushed,
  // so closing an overlay during a route redirect never navigates back out of the new route.
  if (popped.every((item) => item.href === currentHref)) {
    ignorePopCount += 1;
    window.history.go(-popCount);
  } else {
    pushedEntries.length = 0;
  }
}

function scheduleFlush(): void {
  if (flushScheduled || typeof window === "undefined") {
    return;
  }
  flushScheduled = true;
  if (typeof queueMicrotask === "function") {
    queueMicrotask(flushHistory);
  } else {
    Promise.resolve().then(flushHistory);
  }
}

/**
 * Integrates an overlay or sub-view with the browser History API so pressing
 * Back / swipe-back closes only the topmost open layer (LIFO) instead of
 * exiting the app. Closing via UI safely pops the synthetic entry once.
 */
export function useBackToClose(
  isOpen: boolean,
  onClose: () => void,
  stateKey: string = DEFAULT_STATE_KEY
): void {
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!isOpen || typeof window === "undefined") {
      return;
    }

    ensurePopStateListener();

    const entry: OverlayEntry = {
      stateKey,
      onClose: () => onCloseRef.current(),
      closedByPop: false,
    };

    overlayStack.push(entry);
    scheduleFlush();

    return () => {
      if (entry.closedByPop) {
        return;
      }
      const index = overlayStack.indexOf(entry);
      if (index !== -1) {
        overlayStack.splice(index, 1);
        scheduleFlush();
      }
    };
  }, [isOpen, stateKey]);
}
