"use client";

import { AnimatePresence, motion } from "framer-motion";
import { AlertTriangle, Loader2, Trash2, X } from "lucide-react";
import { buttonTap, modalBackdrop, modalPanel } from "@/lib/motion";
import { useBackToClose } from "@/lib/useBackToClose";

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
  useBackToClose(isOpen, onCancel, "confirmDeleteWorkspaceModal");

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="delete-ws-backdrop"
          variants={modalBackdrop}
          initial="hidden"
          animate="visible"
          exit="exit"
          className="fixed inset-0 z-[60] flex items-center justify-center p-4 backdrop-blur-sm"
          style={{ backgroundColor: "var(--backdrop-overlay)" }}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="delete-workspace-title"
          aria-describedby="delete-workspace-description"
        >
          <motion.div
            key="delete-ws-panel"
            variants={modalPanel}
            initial="hidden"
            animate="visible"
            exit="exit"
            className="w-full max-w-md rounded-2xl border border-rose-border bg-surface"
            style={{ boxShadow: "var(--shadow-elevated)" }}
          >
            <div className="flex items-start justify-between gap-3 border-b border-border-subtle px-5 py-4">
              <div className="flex items-center gap-2.5">
                <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-rose-soft text-rose-sem">
                  <AlertTriangle className="h-4 w-4" />
                </div>
                <h2
                  id="delete-workspace-title"
                  className="text-base font-semibold text-primary"
                >
                  Delete Workspace
                </h2>
              </div>
              <button
                type="button"
                onClick={onCancel}
                disabled={deleting}
                className="rounded-lg p-1.5 text-muted transition hover:bg-hover hover:text-primary disabled:opacity-50"
                aria-label="Cancel delete workspace"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="space-y-4 p-5">
              <p
                id="delete-workspace-description"
                className="text-sm leading-relaxed text-secondary"
              >
                Permanently delete &apos;{workspaceTitle}&apos; and all its notes,
                concept graph, questions, and progress?
              </p>
              <p className="text-xs text-muted">This action cannot be undone.</p>

              {error && (
                <p
                  role="alert"
                  className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
                >
                  {error}
                </p>
              )}

              <div className="flex justify-end gap-2.5 pt-1">
                <button
                  type="button"
                  onClick={onCancel}
                  disabled={deleting}
                  className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary disabled:opacity-50"
                >
                  Cancel
                </button>
                <motion.button
                  type="button"
                  whileTap={buttonTap}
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
                </motion.button>
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
