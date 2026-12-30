"use client";

import { Globe, Loader2, SlidersHorizontal, Trash2, X } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";
import {
  updateWorkspaceSettings,
  type WorkspaceBKTSettings,
} from "@/lib/api";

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

interface BKTFormValues {
  p_init: string;
  p_transit: string;
  p_slip: string;
  p_guess: string;
  mastery_threshold: string;
}

function toFormValues(settings: WorkspaceBKTSettings): BKTFormValues {
  return {
    p_init: String(settings.p_init),
    p_transit: String(settings.p_transit),
    p_slip: String(settings.p_slip),
    p_guess: String(settings.p_guess),
    mastery_threshold: String(settings.mastery_threshold),
  };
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
  const [form, setForm] = useState<BKTFormValues>(() => toFormValues(settings));
  const [publicEnabled, setPublicEnabled] = useState<boolean>(isPublic);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isOpen) {
      setForm(toFormValues(settings));
      setPublicEnabled(isPublic);
      setError(null);
    }
  }, [isOpen, settings, isPublic]);

  if (!isOpen) {
    return null;
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    const parsed: WorkspaceBKTSettings = {
      p_init: Number(form.p_init),
      p_transit: Number(form.p_transit),
      p_slip: Number(form.p_slip),
      p_guess: Number(form.p_guess),
      mastery_threshold: Number(form.mastery_threshold),
    };

    for (const [key, val] of Object.entries(parsed)) {
      if (!Number.isFinite(val)) {
        setError(`${key} must be a valid number.`);
        return;
      }
    }

    if (parsed.p_init < 0 || parsed.p_init > 1) {
      setError("p_init must be between 0.0 and 1.0.");
      return;
    }
    if (parsed.p_transit < 0 || parsed.p_transit > 1) {
      setError("p_transit must be between 0.0 and 1.0.");
      return;
    }
    if (parsed.p_slip < 0 || parsed.p_slip >= 1) {
      setError("p_slip must be >= 0.0 and < 1.0.");
      return;
    }
    if (parsed.p_guess < 0 || parsed.p_guess >= 1) {
      setError("p_guess must be >= 0.0 and < 1.0.");
      return;
    }
    if (parsed.mastery_threshold <= 0 || parsed.mastery_threshold > 1) {
      setError("mastery_threshold must be > 0.0 and <= 1.0.");
      return;
    }

    setSaving(true);
    try {
      const response = await updateWorkspaceSettings(workspaceId, {
        ...parsed,
        is_public: publicEnabled,
      });
      await onSaved(response.settings, response.is_public);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update workspace settings.");
    } finally {
      setSaving(false);
    }
  }

  const fields: Array<{
    key: keyof BKTFormValues;
    label: string;
    description: string;
    min: string;
    max: string;
  }> = [
    {
      key: "p_init",
      label: "Initial Mastery (p_init)",
      description: "Prior probability a learner already knows an unpracticed concept (0.0 – 1.0).",
      min: "0",
      max: "1",
    },
    {
      key: "p_transit",
      label: "Learning Rate (p_transit)",
      description: "Probability of transitioning from unmastered to mastered per attempt (0.0 – 1.0).",
      min: "0",
      max: "1",
    },
    {
      key: "p_slip",
      label: "Slip Probability (p_slip)",
      description: "Probability of answering incorrectly despite knowing the concept (0.0 – < 1.0).",
      min: "0",
      max: "0.99",
    },
    {
      key: "p_guess",
      label: "Guess Probability (p_guess)",
      description: "Probability of guessing correctly without mastery (0.0 – < 1.0).",
      min: "0",
      max: "0.99",
    },
    {
      key: "mastery_threshold",
      label: "Mastery Threshold (mastery_threshold)",
      description: "Target p_mastery required to mark a concept as Mastered (> 0.0 – 1.0).",
      min: "0.01",
      max: "1",
    },
  ];

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="bkt-settings-title"
    >
      <div className="w-full max-w-lg rounded-2xl border border-zinc-800 bg-zinc-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400">
              <SlidersHorizontal className="h-4 w-4" />
            </div>
            <div>
              <h2 id="bkt-settings-title" className="text-base font-semibold text-zinc-100">
                Workspace BKT Settings
              </h2>
              <p className="truncate text-xs text-zinc-400">{workspaceTitle}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100"
            aria-label="Close settings modal"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4 p-5">
          {fields.map((field) => (
            <div
              key={field.key}
              className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-3.5"
            >
              <div className="flex items-center justify-between gap-4">
                <label
                  htmlFor={`setting-${field.key}`}
                  className="text-sm font-medium text-zinc-100"
                >
                  {field.label}
                </label>
                <input
                  id={`setting-${field.key}`}
                  type="number"
                  step="0.01"
                  min={field.min}
                  max={field.max}
                  value={form[field.key]}
                  disabled={saving}
                  onChange={(e) =>
                    setForm((prev) => ({ ...prev, [field.key]: e.target.value }))
                  }
                  className="w-24 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-right font-mono text-sm text-zinc-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <p className="mt-1 text-xs text-zinc-400">{field.description}</p>
            </div>
          ))}

          {/* Public Guest Preview Toggle */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-950/60 p-3.5">
            <div className="flex items-center justify-between gap-4">
              <div className="flex items-start gap-2.5">
                <Globe className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                <div>
                  <label
                    htmlFor="setting-is-public"
                    className="text-sm font-medium text-zinc-100"
                  >
                    Public Guest Preview
                  </label>
                  <p className="mt-0.5 text-xs text-zinc-400">
                    Allow visitors on /explore to inspect this concept graph and try
                    cached sample questions without signing up. Your personal mastery
                    and Gemini quota are never exposed.
                  </p>
                </div>
              </div>
              <button
                id="setting-is-public"
                type="button"
                role="switch"
                aria-checked={publicEnabled}
                disabled={saving}
                onClick={() => setPublicEnabled((prev) => !prev)}
                className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border transition focus:outline-none focus:ring-2 focus:ring-sky-500 disabled:cursor-not-allowed disabled:opacity-50 ${
                  publicEnabled
                    ? "border-sky-400 bg-sky-500"
                    : "border-zinc-700 bg-zinc-800"
                }`}
              >
                <span
                  className={`inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${
                    publicEnabled ? "translate-x-6" : "translate-x-1"
                  }`}
                />
              </button>
            </div>
          </div>

          {error && (
            <p
              role="alert"
              className="rounded-xl border border-rose-800/70 bg-rose-950/50 px-3.5 py-2.5 text-sm text-rose-200"
            >
              {error}
            </p>
          )}

          <div className="flex flex-wrap items-center justify-between gap-2.5 pt-1">
            {onRequestDelete ? (
              <button
                type="button"
                onClick={() => {
                  onClose();
                  onRequestDelete();
                }}
                disabled={saving}
                className="flex items-center gap-1.5 rounded-xl border border-rose-800/70 bg-rose-950/40 px-3.5 py-2 text-sm font-medium text-rose-200 transition hover:bg-rose-900/50 disabled:opacity-50"
              >
                <Trash2 className="h-4 w-4" />
                Delete Workspace
              </button>
            ) : (
              <div />
            )}
            <div className="flex gap-2.5">
              <button
                type="button"
                onClick={onClose}
                disabled={saving}
                className="rounded-xl border border-zinc-700 px-4 py-2 text-sm font-medium text-zinc-300 transition hover:bg-zinc-800"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2 text-sm font-semibold text-zinc-950 transition hover:bg-sky-400 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {saving ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Saving...
                  </>
                ) : (
                  "Save Settings"
                )}
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  );
}
