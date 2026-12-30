"use client";

import { AlertTriangle, Loader2, Trash2, X } from "lucide-react";

interface ConfirmDeleteWorkspaceModalProps {
  isOpen: boolean;
  workspaceTitle: string;
  deleting: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: () => void;
}

export function ConfirmDeleteWorkspaceModal({
  isOpen,
  workspaceTitle,
  deleting,
  error,
  onCancel,
  onConfirm,
}: ConfirmDeleteWorkspaceModalProps) {
  if (!isOpen) {
    return null;
  }

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="delete-workspace-title"
      aria-describedby="delete-workspace-description"
    >
      <div className="w-full max-w-md rounded-2xl border border-rose-900/70 bg-zinc-900 shadow-2xl">
        <div className="flex items-start justify-between gap-3 border-b border-zinc-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-500/15 text-rose-400">
              <AlertTriangle className="h-4 w-4" />
            </div>
            <h2
              id="delete-workspace-title"
              className="text-base font-semibold text-zinc-100"
            >
              Delete Workspace
            </h2>
          </div>
          <button
            type="button"
            onClick={onCancel}
            disabled={deleting}
            className="rounded-lg p-1.5 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-50"
            aria-label="Cancel delete workspace"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 p-5">
          <p
            id="delete-workspace-description"
            className="text-sm leading-relaxed text-zinc-200"
          >
            Permanently delete &apos;{workspaceTitle}&apos; and all its notes,
            concept graph, questions, and progress?
          </p>
          <p className="text-xs text-zinc-400">
            This action cannot be undone.
          </p>

          {error && (
            <p
              role="alert"
              className="rounded-xl border border-rose-800/70 bg-rose-950/50 px-3.5 py-2.5 text-sm text-rose-200"
            >
              {error}
            </p>
          )}

          <div className="flex justify-end gap-2.5 pt-1">
            <button
              type="button"
              onClick={onCancel}
              disabled={deleting}
              className="rounded-xl border border-zinc-700 px-4 py-2 text-sm font-medium text-zinc-300 transition hover:bg-zinc-800 disabled:opacity-50"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={onConfirm}
              disabled={deleting}
              className="flex items-center gap-2 rounded-xl bg-rose-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-rose-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              {deleting ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  Deleting...
                </>
              ) : (
                <>
                  <Trash2 className="h-4 w-4" />
                  Delete Permanently
                </>
              )}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
