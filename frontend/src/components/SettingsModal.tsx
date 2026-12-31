"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  CheckCircle2,
  ChevronDown,
  Globe,
  Loader2,
  RotateCcw,
  SlidersHorizontal,
  Trash2,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useRef, useState } from "react";
import {
  updateWorkspaceSettings,
  type WorkspaceBKTSettings,
} from "@/lib/api";
import {
  buttonTap,
  modalBackdrop,
  modalPanel,
  SPRING_ACCORDION,
} from "@/lib/motion";
import { useBackToClose } from "@/lib/useBackToClose";

interface SettingsModalProps {
  isOpen: boolean;
  workspaceId: string;
  workspaceTitle: string;
  settings: WorkspaceBKTSettings;
  isPublic: boolean;
  onClose: () => void;
  onSaved: (updated: WorkspaceBKTSettings, isPublic: boolean) => Promise<void>;
  onRequestDelete?: () => void;
}

interface PercentFormValues {
  mastery_threshold: string;
  p_init: string;
  p_transit: string;
  p_guess: string;
  p_slip: string;
}

type AdvancedKey = "p_init" | "p_transit" | "p_guess" | "p_slip";

const MASTERY_GOAL_MIN = 50;
const MASTERY_GOAL_MAX = 100;
const ADVANCED_MIN = 1;
const ADVANCED_MAX = 99;
const SAVE_CLOSE_DELAY_MS = 850;

// Mirrors centralized backend defaults (backend/app/core/config.py) as whole-number percentages.
const DEFAULT_ADVANCED_SCORING_PCT: Record<AdvancedKey, number> = {
  p_init: 25,
  p_transit: 15,
  p_guess: 20,
  p_slip: 10,
};

const ADVANCED_FIELDS: ReadonlyArray<{
  key: AdvancedKey;
  label: string;
  description: string;
}> = [
  {
    key: "p_init",
    label: "Starting Confidence",
    description: "Your starting score on a brand-new topic before answering anything.",
  },
  {
    key: "p_transit",
    label: "Learning Speed",
    description: "How fast your score rises after you answer a question right.",
  },
  {
    key: "p_guess",
    label: "Lucky Guess Chance",
    description: "Estimated chance of guessing correctly without knowing the topic.",
  },
  {
    key: "p_slip",
    label: "Careless Mistake Chance",
    description: "Estimated chance of missing a question even when you know the topic.",
  },
];

function clampInt(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) {
    return min;
  }
  return Math.min(max, Math.max(min, Math.round(value)));
}

function toPercentForm(settings: WorkspaceBKTSettings): PercentFormValues {
  return {
    mastery_threshold: String(
      clampInt(settings.mastery_threshold * 100, MASTERY_GOAL_MIN, MASTERY_GOAL_MAX)
    ),
    p_init: String(clampInt(settings.p_init * 100, ADVANCED_MIN, ADVANCED_MAX)),
    p_transit: String(clampInt(settings.p_transit * 100, ADVANCED_MIN, ADVANCED_MAX)),
    p_guess: String(clampInt(settings.p_guess * 100, ADVANCED_MIN, ADVANCED_MAX)),
    p_slip: String(clampInt(settings.p_slip * 100, ADVANCED_MIN, ADVANCED_MAX)),
  };
}

function getSliderValue(raw: string, min: number, max: number): number {
  const num = Number(raw);
  if (raw.trim() === "" || !Number.isFinite(num)) {
    return min;
  }
  return clampInt(num, min, max);
}

function normalizePercentInput(raw: string, max: number): string | null {
  const trimmed = raw.trim();
  if (trimmed === "") {
    return "";
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num)) {
    return null;
  }
  if (num > max) {
    return String(max);
  }
  if (num < 0) {
    return "0";
  }
  return String(Math.trunc(num));
}

function percentToDecimal(pct: number, min: number, max: number): number {
  const clamped = clampInt(pct, min, max);
  return Number((clamped / 100).toFixed(2));
}

export function SettingsModal({
  isOpen,
  workspaceId,
  workspaceTitle,
  settings,
  isPublic,
  onClose,
  onSaved,
  onRequestDelete,
}: SettingsModalProps) {
  const [form, setForm] = useState<PercentFormValues>(() => toPercentForm(settings));
  const [publicEnabled, setPublicEnabled] = useState<boolean>(isPublic);
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const closeTimerRef = useRef<number | null>(null);

  useBackToClose(
    isOpen,
    () => {
      if (!saving) {
        onClose();
      }
    },
    "settingsModal"
  );

  const wasOpenRef = useRef(false);

  useEffect(() => {
    if (isOpen && !wasOpenRef.current) {
      setForm(toPercentForm(settings));
      setPublicEnabled(isPublic);
      setAdvancedOpen(false);
      setError(null);
      setNotice(null);
    }
    wasOpenRef.current = isOpen;
  }, [isOpen, settings, isPublic]);

  useEffect(() => {
    if (!isOpen && closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
        closeTimerRef.current = null;
      }
    };
  }, [isOpen]);

  function handlePercentChange(key: keyof PercentFormValues, raw: string, max: number) {
    setError(null);
    setNotice(null);
    const next = normalizePercentInput(raw, max);
    if (next === null) {
      return;
    }
    setForm((prev) => ({ ...prev, [key]: next }));
  }

  function handlePercentBlur(key: keyof PercentFormValues, min: number, max: number) {
    setForm((prev) => {
      const raw = prev[key].trim();
      const clamped = raw === "" ? min : clampInt(Number(raw), min, max);
      return { ...prev, [key]: String(clamped) };
    });
  }

  function handleSliderChange(key: keyof PercentFormValues, value: string, min: number, max: number) {
    setError(null);
    setNotice(null);
    const clamped = clampInt(Number(value), min, max);
    setForm((prev) => ({ ...prev, [key]: String(clamped) }));
  }

  function handleResetAdvancedDefaults() {
    setError(null);
    setForm((prev) => ({
      ...prev,
      p_init: String(DEFAULT_ADVANCED_SCORING_PCT.p_init),
      p_transit: String(DEFAULT_ADVANCED_SCORING_PCT.p_transit),
      p_guess: String(DEFAULT_ADVANCED_SCORING_PCT.p_guess),
      p_slip: String(DEFAULT_ADVANCED_SCORING_PCT.p_slip),
    }));
    setNotice("Defaults restored — click Save Settings to apply.");
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setNotice(null);

    const fieldChecks: ReadonlyArray<{
      key: keyof PercentFormValues;
      label: string;
      min: number;
      max: number;
    }> = [
      { key: "mastery_threshold", label: "Mastery Goal", min: MASTERY_GOAL_MIN, max: MASTERY_GOAL_MAX },
      { key: "p_init", label: "Starting Confidence", min: ADVANCED_MIN, max: ADVANCED_MAX },
      { key: "p_transit", label: "Learning Speed", min: ADVANCED_MIN, max: ADVANCED_MAX },
      { key: "p_guess", label: "Lucky Guess Chance", min: ADVANCED_MIN, max: ADVANCED_MAX },
      { key: "p_slip", label: "Careless Mistake Chance", min: ADVANCED_MIN, max: ADVANCED_MAX },
    ];

    const clampedPct = {} as Record<keyof PercentFormValues, number>;
    for (const check of fieldChecks) {
      const raw = form[check.key].trim();
      const parsedNum = Number(raw);
      if (raw === "" || !Number.isFinite(parsedNum)) {
        setError(`${check.label} must be a whole number between ${check.min}% and ${check.max}%.`);
        return;
      }
      clampedPct[check.key] = clampInt(parsedNum, check.min, check.max);
    }

    // Sync inputs to strictly clamped values immediately before sending.
    setForm({
      mastery_threshold: String(clampedPct.mastery_threshold),
      p_init: String(clampedPct.p_init),
      p_transit: String(clampedPct.p_transit),
      p_guess: String(clampedPct.p_guess),
      p_slip: String(clampedPct.p_slip),
    });

    const payload: WorkspaceBKTSettings = {
      mastery_threshold: percentToDecimal(clampedPct.mastery_threshold, MASTERY_GOAL_MIN, MASTERY_GOAL_MAX),
      p_init: percentToDecimal(clampedPct.p_init, ADVANCED_MIN, ADVANCED_MAX),
      p_transit: percentToDecimal(clampedPct.p_transit, ADVANCED_MIN, ADVANCED_MAX),
      p_guess: percentToDecimal(clampedPct.p_guess, ADVANCED_MIN, ADVANCED_MAX),
      p_slip: percentToDecimal(clampedPct.p_slip, ADVANCED_MIN, ADVANCED_MAX),
    };

    // Final safety guard: never transmit NaN or values outside (0, 1].
    for (const value of Object.values(payload)) {
      if (!Number.isFinite(value) || value <= 0 || value > 1) {
        setError("One or more settings are out of range. Please check your percentages.");
        return;
      }
    }
    if (payload.p_guess >= 1 || payload.p_slip >= 1) {
      setError("Guess and mistake chances must stay between 1% and 99%.");
      return;
    }

    setSaving(true);
    try {
      const response = await updateWorkspaceSettings(workspaceId, {
        ...payload,
        is_public: publicEnabled,
      });
      await onSaved(response.settings, response.is_public);
      setNotice("Settings saved.");
      closeTimerRef.current = window.setTimeout(() => {
        onClose();
      }, SAVE_CLOSE_DELAY_MS);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  }

  const masteryGoalSlider = getSliderValue(
    form.mastery_threshold,
    MASTERY_GOAL_MIN,
    MASTERY_GOAL_MAX
  );

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="settings-backdrop"
          variants={modalBackdrop}
          initial="hidden"
          animate="visible"
          exit="exit"
          className="fixed inset-0 z-50 flex items-center justify-center p-4 backdrop-blur-sm"
          style={{ backgroundColor: "var(--backdrop-overlay)" }}
          role="dialog"
          aria-modal="true"
          aria-labelledby="bkt-settings-title"
        >
          <motion.div
            key="settings-panel"
            variants={modalPanel}
            initial="hidden"
            animate="visible"
            exit="exit"
            className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-border-subtle bg-surface"
            style={{ boxShadow: "var(--shadow-elevated)" }}
          >
            {/* Header */}
            <div className="flex items-center justify-between border-b border-border-subtle px-5 py-4">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-accent-soft text-accent-text">
                  <SlidersHorizontal className="h-4 w-4" />
                </div>
                <div className="min-w-0">
                  <h2 id="bkt-settings-title" className="text-base font-semibold text-primary">
                    Settings
                  </h2>
                  <p className="truncate text-xs text-muted">{workspaceTitle}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                disabled={saving}
                className="rounded-lg p-1.5 text-muted transition hover:bg-hover hover:text-primary"
                aria-label="Close settings modal"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <form onSubmit={handleSubmit} className="space-y-4 p-5">
              {/* Primary Setting: Mastery Goal (50%–100%) */}
              <div className="rounded-xl border border-border-subtle bg-subtle p-4">
                <div className="flex items-center justify-between gap-4">
                  <label
                    htmlFor="setting-mastery_threshold"
                    className="text-sm font-semibold text-primary"
                  >
                    Mastery Goal
                  </label>
                  <div className="flex items-center gap-1.5">
                    <input
                      id="setting-mastery_threshold"
                      type="number"
                      inputMode="numeric"
                      step={1}
                      min={MASTERY_GOAL_MIN}
                      max={MASTERY_GOAL_MAX}
                      value={form.mastery_threshold}
                      disabled={saving}
                      onChange={(e) =>
                        handlePercentChange("mastery_threshold", e.target.value, MASTERY_GOAL_MAX)
                      }
                      onBlur={() =>
                        handlePercentBlur("mastery_threshold", MASTERY_GOAL_MIN, MASTERY_GOAL_MAX)
                      }
                      className="w-16 rounded-lg border border-border-strong bg-surface px-2 py-1 text-right font-mono text-sm font-semibold tabular-nums text-primary focus:border-accent focus:outline-none"
                    />
                    <span className="text-xs font-medium text-muted">%</span>
                  </div>
                </div>

                <input
                  type="range"
                  aria-label="Mastery Goal percentage"
                  min={MASTERY_GOAL_MIN}
                  max={MASTERY_GOAL_MAX}
                  step={1}
                  value={masteryGoalSlider}
                  disabled={saving}
                  onChange={(e) =>
                    handleSliderChange(
                      "mastery_threshold",
                      e.target.value,
                      MASTERY_GOAL_MIN,
                      MASTERY_GOAL_MAX
                    )
                  }
                  className="mt-3 h-1.5 w-full cursor-pointer appearance-none rounded-full bg-border-strong accent-indigo-600 disabled:cursor-not-allowed disabled:opacity-50 dark:accent-indigo-500"
                />
                <div className="mt-1 flex justify-between font-mono text-[10px] text-muted">
                  <span>{MASTERY_GOAL_MIN}%</span>
                  <span>{MASTERY_GOAL_MAX}%</span>
                </div>
                <p className="mt-2 text-xs text-muted">
                  How high your mastery score needs to be before a topic turns green (Mastered).
                </p>
              </div>

              {/* Public Guest Preview Toggle */}
              <div className="rounded-xl border border-border-subtle bg-subtle p-4">
                <div className="flex items-center justify-between gap-4">
                  <div className="flex items-start gap-2.5">
                    <Globe className="mt-0.5 h-4 w-4 shrink-0 text-accent-text" />
                    <div>
                      <label
                        htmlFor="setting-is-public"
                        className="text-sm font-semibold text-primary"
                      >
                        Public Guest Preview
                      </label>
                      <p className="mt-0.5 text-xs text-muted">
                        Let others view this topic map in read-only mode.
                      </p>
                    </div>
                  </div>
                  <button
                    id="setting-is-public"
                    type="button"
                    role="switch"
                    aria-checked={publicEnabled}
                    disabled={saving}
                    onClick={() => {
                      setNotice(null);
                      setPublicEnabled((prev) => !prev);
                    }}
                    className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border transition focus:outline-none focus:ring-2 focus:ring-accent/50 disabled:cursor-not-allowed disabled:opacity-50 ${
                      publicEnabled
                        ? "border-accent bg-accent"
                        : "border-border-strong bg-hover"
                    }`}
                  >
                    <span
                      className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition-transform ${
                        publicEnabled ? "translate-x-6" : "translate-x-1"
                      }`}
                    />
                  </button>
                </div>
              </div>

              {/* Collapsed-by-default Accordion: Advanced Scoring Settings */}
              <div className="overflow-hidden rounded-xl border border-border-subtle bg-subtle">
                <button
                  type="button"
                  aria-expanded={advancedOpen}
                  onClick={() => setAdvancedOpen((prev) => !prev)}
                  className="flex w-full items-center justify-between px-4 py-3 text-left text-xs font-semibold text-secondary transition hover:bg-hover/60 hover:text-primary"
                >
                  <span>Advanced Scoring Settings</span>
                  <ChevronDown
                    className={`h-4 w-4 text-muted transition-transform duration-200 ${
                      advancedOpen ? "rotate-180" : ""
                    }`}
                  />
                </button>

                <AnimatePresence initial={false}>
                  {advancedOpen && (
                    <motion.div
                      key="advanced-scoring-panel"
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: "auto" }}
                      exit={{ opacity: 0, height: 0 }}
                      transition={SPRING_ACCORDION}
                      className="overflow-hidden border-t border-border-subtle"
                    >
                      <div className="space-y-3 p-4">
                        {ADVANCED_FIELDS.map((field) => {
                          const sliderVal = getSliderValue(
                            form[field.key],
                            ADVANCED_MIN,
                            ADVANCED_MAX
                          );
                          return (
                            <div
                              key={field.key}
                              className="rounded-lg border border-border-subtle bg-surface p-3"
                            >
                              <div className="flex items-center justify-between gap-3">
                                <label
                                  htmlFor={`setting-${field.key}`}
                                  className="text-xs font-semibold text-primary"
                                >
                                  {field.label}
                                </label>
                                <div className="flex items-center gap-1">
                                  <input
                                    id={`setting-${field.key}`}
                                    type="number"
                                    inputMode="numeric"
                                    step={1}
                                    min={ADVANCED_MIN}
                                    max={ADVANCED_MAX}
                                    value={form[field.key]}
                                    disabled={saving}
                                    onChange={(e) =>
                                      handlePercentChange(field.key, e.target.value, ADVANCED_MAX)
                                    }
                                    onBlur={() =>
                                      handlePercentBlur(field.key, ADVANCED_MIN, ADVANCED_MAX)
                                    }
                                    className="w-14 rounded-md border border-border-strong bg-subtle px-2 py-1 text-right font-mono text-xs font-semibold tabular-nums text-primary focus:border-accent focus:outline-none"
                                  />
                                  <span className="text-[11px] font-medium text-muted">%</span>
                                </div>
                              </div>

                              <input
                                type="range"
                                aria-label={`${field.label} percentage`}
                                min={ADVANCED_MIN}
                                max={ADVANCED_MAX}
                                step={1}
                                value={sliderVal}
                                disabled={saving}
                                onChange={(e) =>
                                  handleSliderChange(
                                    field.key,
                                    e.target.value,
                                    ADVANCED_MIN,
                                    ADVANCED_MAX
                                  )
                                }
                                className="mt-2.5 h-1.5 w-full cursor-pointer appearance-none rounded-full bg-border-strong accent-indigo-600 disabled:cursor-not-allowed disabled:opacity-50 dark:accent-indigo-500"
                              />
                              <p className="mt-1.5 text-[11px] text-muted">{field.description}</p>
                            </div>
                          );
                        })}

                        <div className="flex justify-end pt-1">
                          <button
                            type="button"
                            disabled={saving}
                            onClick={handleResetAdvancedDefaults}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-border-subtle bg-surface px-2.5 py-1.5 text-[11px] font-medium text-secondary transition hover:border-border-strong hover:bg-hover hover:text-primary disabled:opacity-50"
                          >
                            <RotateCcw className="h-3 w-3" />
                            Reset to Defaults
                          </button>
                        </div>
                      </div>
                    </motion.div>
                  )}
                </AnimatePresence>
              </div>

              {error && (
                <p
                  role="alert"
                  className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-xs font-medium text-rose-text"
                >
                  {error}
                </p>
              )}

              {notice && !error && (
                <p
                  role="status"
                  className="flex items-center gap-2 rounded-xl border border-mastered-border bg-mastered-soft px-3.5 py-2.5 text-xs font-medium text-mastered-text"
                >
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                  {notice}
                </p>
              )}

              <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1">
                {onRequestDelete ? (
                  <motion.button
                    type="button"
                    whileTap={buttonTap}
                    onClick={() => {
                      onClose();
                      onRequestDelete();
                    }}
                    disabled={saving}
                    className="flex items-center gap-1.5 rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2 text-sm font-medium text-rose-text transition hover:opacity-90 disabled:opacity-50"
                  >
                    <Trash2 className="h-4 w-4" />
                    Delete Workspace
                  </motion.button>
                ) : (
                  <div />
                )}
                <div className="flex gap-2.5">
                  <button
                    type="button"
                    onClick={onClose}
                    disabled={saving}
                    className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary"
                  >
                    Cancel
                  </button>
                  <motion.button
                    type="submit"
                    whileTap={buttonTap}
                    disabled={saving}
                    className="flex items-center gap-2 rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {saving ? (
                      <>
                        <Loader2 className="h-4 w-4 animate-spin" />
                        Saving...
                      </>
                    ) : (
                      "Save Settings"
                    )}
                  </motion.button>
                </div>
              </div>
            </form>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
