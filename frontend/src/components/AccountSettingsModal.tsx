"use client";

import { AnimatePresence, motion } from "framer-motion";
import {
  AlertTriangle,
  Eye,
  EyeOff,
  Loader2,
  Trash2,
  User as UserIcon,
  X,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { ApiError, deleteAccount, type AuthUser } from "@/lib/api";
import { buttonTap, modalBackdrop, modalPanel } from "@/lib/motion";
import { useBackToClose } from "@/lib/useBackToClose";

interface AccountSettingsModalProps {
  isOpen: boolean;
  user: AuthUser;
  workspaceCount: number;
  onClose: () => void;
  onDeleted: () => void;
  onUnauthorized: () => void;
}

export function AccountSettingsModal({
  isOpen,
  user,
  workspaceCount,
  onClose,
  onDeleted,
  onUnauthorized,
}: AccountSettingsModalProps) {
  const isGoogleAccount = user.auth_provider === "google";
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [password, setPassword] = useState("");
  const [confirmEmail, setConfirmEmail] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const emailMatches =
    confirmEmail.trim().toLowerCase() === user.email.trim().toLowerCase();
  const canSubmitDelete = isGoogleAccount ? emailMatches : Boolean(password);

  useBackToClose(
    isOpen,
    () => {
      if (!deleting) {
        onClose();
      }
    },
    "accountSettingsModal"
  );

  useBackToClose(
    isOpen && confirmingDelete,
    () => {
      if (!deleting) {
        setConfirmingDelete(false);
        setPassword("");
        setConfirmEmail("");
        setError(null);
      }
    },
    "accountDeleteConfirm"
  );

  useEffect(() => {
    if (isOpen) {
      setConfirmingDelete(false);
      setPassword("");
      setConfirmEmail("");
      setShowPassword(false);
      setDeleting(false);
      setError(null);
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !deleting) {
        if (confirmingDelete) {
          setConfirmingDelete(false);
          setPassword("");
          setConfirmEmail("");
          setError(null);
        } else {
          onClose();
        }
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, deleting, confirmingDelete, onClose]);

  async function handleDeleteSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmitDelete || deleting) {
      return;
    }
    setDeleting(true);
    setError(null);
    try {
      await deleteAccount(
        isGoogleAccount
          ? { confirm_email: confirmEmail.trim() }
          : { password }
      );
      onDeleted();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized();
        return;
      }
      setError(
        err instanceof Error
          ? err.message
          : isGoogleAccount
            ? "Failed to delete account. Please check your email and try again."
            : "Failed to delete account. Please check your password and try again."
      );
    } finally {
      setDeleting(false);
    }
  }

  const joinedDate = (() => {
    const parsed = new Date(user.created_at);
    if (Number.isNaN(parsed.getTime())) {
      return null;
    }
    return parsed.toLocaleDateString(undefined, {
      year: "numeric",
      month: "short",
      day: "numeric",
    });
  })();

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="account-modal-backdrop"
          variants={modalBackdrop}
          initial="hidden"
          animate="visible"
          exit="exit"
          onClick={() => {
            if (!deleting) {
              onClose();
            }
          }}
          className="fixed inset-0 z-[60] flex items-center justify-center p-4 backdrop-blur-sm"
          style={{ backgroundColor: "var(--backdrop-overlay)" }}
          role={confirmingDelete ? "alertdialog" : "dialog"}
          aria-modal="true"
          aria-labelledby="account-settings-title"
          aria-describedby={
            confirmingDelete ? "delete-account-description" : undefined
          }
        >
          <motion.div
            key="account-modal-panel"
            variants={modalPanel}
            initial="hidden"
            animate="visible"
            exit="exit"
            onClick={(e) => e.stopPropagation()}
            className={`w-full max-w-md rounded-2xl border bg-surface ${
              confirmingDelete ? "border-rose-border" : "border-border-subtle"
            }`}
            style={{ boxShadow: "var(--shadow-elevated)" }}
          >
            <div className="flex items-start justify-between gap-3 border-b border-border-subtle px-5 py-4">
              <div className="flex items-center gap-2.5">
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
                    confirmingDelete
                      ? "bg-rose-soft text-rose-sem"
                      : "bg-accent-soft text-accent-text"
                  }`}
                >
                  {confirmingDelete ? (
                    <AlertTriangle className="h-4 w-4" />
                  ) : (
                    <UserIcon className="h-4 w-4" />
                  )}
                </div>
                <div>
                  <h2
                    id="account-settings-title"
                    className="text-base font-semibold text-primary"
                  >
                    {confirmingDelete ? "Delete Account" : "Account Settings"}
                  </h2>
                  <p className="truncate text-xs text-muted">{user.email}</p>
                </div>
              </div>
              <button
                type="button"
                onClick={onClose}
                disabled={deleting}
                className="rounded-lg p-1.5 text-muted transition hover:bg-hover hover:text-primary disabled:opacity-50"
                aria-label="Close account settings"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            {!confirmingDelete ? (
              <div className="space-y-4 p-5">
                <div className="rounded-xl border border-border-subtle bg-subtle p-4 space-y-2">
                  <div className="flex items-center justify-between gap-3 text-sm">
                    <span className="text-muted">Name</span>
                    <span className="truncate font-medium text-primary">
                      {user.full_name}
                    </span>
                  </div>
                  <div className="flex items-center justify-between gap-3 text-sm">
                    <span className="text-muted">Email</span>
                    <span className="truncate font-medium text-primary">
                      {user.email}
                    </span>
                  </div>
                  {isGoogleAccount && (
                    <div className="flex items-center justify-between gap-3 text-sm">
                      <span className="text-muted">Sign-in</span>
                      <span className="text-secondary">Google</span>
                    </div>
                  )}
                  <div className="flex items-center justify-between gap-3 text-sm">
                    <span className="text-muted">Workspaces</span>
                    <span className="font-mono font-medium text-primary">
                      {workspaceCount}
                    </span>
                  </div>
                  {joinedDate && (
                    <div className="flex items-center justify-between gap-3 text-sm">
                      <span className="text-muted">Member since</span>
                      <span className="text-secondary">{joinedDate}</span>
                    </div>
                  )}
                </div>

                {/* Danger Zone */}
                <div className="rounded-xl border border-rose-border bg-rose-soft/50 p-4 space-y-3">
                  <div>
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-rose-text">
                      Danger Zone
                    </h3>
                    <p className="mt-1 text-xs leading-relaxed text-secondary">
                      Permanently delete your account and all owned workspaces,
                      uploaded PDFs, notes, concept graphs, and mastery history.
                    </p>
                  </div>
                  <motion.button
                    type="button"
                    whileTap={buttonTap}
                    onClick={() => {
                      setConfirmingDelete(true);
                      setPassword("");
                      setConfirmEmail("");
                      setShowPassword(false);
                      setError(null);
                    }}
                    className="flex w-full items-center justify-center gap-2 rounded-xl border border-rose-border bg-surface px-4 py-2 text-sm font-semibold text-rose-text transition hover:bg-rose-600 hover:text-white hover:border-rose-600"
                  >
                    <Trash2 className="h-4 w-4" />
                    Delete Account
                  </motion.button>
                </div>

                <div className="flex justify-end pt-1">
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary"
                  >
                    Close
                  </button>
                </div>
              </div>
            ) : (
              <form
                onSubmit={(e) => void handleDeleteSubmit(e)}
                className="space-y-4 p-5"
              >
                <p
                  id="delete-account-description"
                  className="text-sm leading-relaxed text-secondary"
                >
                  This permanently deletes your account, all uploaded PDFs,
                  notes, concept graphs, and mastery history.{" "}
                  {isGoogleAccount ? (
                    <>
                      Type{" "}
                      <span className="font-medium text-primary">
                        {user.email}
                      </span>{" "}
                      to confirm.
                    </>
                  ) : (
                    "Enter your password to confirm."
                  )}
                </p>

                {isGoogleAccount ? (
                  <div className="space-y-1.5">
                    <label
                      htmlFor="delete-account-email"
                      className="block text-xs font-medium text-secondary"
                    >
                      Confirm Email Address
                    </label>
                    <input
                      id="delete-account-email"
                      type="email"
                      autoComplete="off"
                      autoFocus
                      required
                      disabled={deleting}
                      value={confirmEmail}
                      onChange={(e) => setConfirmEmail(e.target.value)}
                      placeholder={user.email}
                      className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2.5 text-sm text-primary placeholder:text-muted/70 transition focus:border-rose-border focus:outline-none disabled:opacity-60"
                    />
                  </div>
                ) : (
                  <div className="space-y-1.5">
                    <label
                      htmlFor="delete-account-password"
                      className="block text-xs font-medium text-secondary"
                    >
                      Current Password
                    </label>
                    <div className="relative">
                      <input
                        id="delete-account-password"
                        type={showPassword ? "text" : "password"}
                        autoComplete="current-password"
                        autoFocus
                        required
                        disabled={deleting}
                        value={password}
                        onChange={(e) => setPassword(e.target.value)}
                        placeholder="Enter your password"
                        className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2.5 pr-10 text-sm text-primary placeholder:text-muted/70 transition focus:border-rose-border focus:outline-none disabled:opacity-60"
                      />
                      <button
                        type="button"
                        onClick={() => setShowPassword((prev) => !prev)}
                        disabled={deleting}
                        className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-muted transition hover:text-primary disabled:opacity-50"
                        aria-label={
                          showPassword ? "Hide password" : "Show password"
                        }
                      >
                        {showPassword ? (
                          <EyeOff className="h-4 w-4" />
                        ) : (
                          <Eye className="h-4 w-4" />
                        )}
                      </button>
                    </div>
                  </div>
                )}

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
                    onClick={() => {
                      setConfirmingDelete(false);
                      setPassword("");
                      setConfirmEmail("");
                      setError(null);
                    }}
                    disabled={deleting}
                    className="rounded-xl border border-border-subtle bg-surface px-4 py-2 text-sm font-medium text-secondary transition hover:bg-hover hover:text-primary disabled:opacity-50"
                  >
                    Cancel
                  </button>
                  <motion.button
                    type="submit"
                    whileTap={buttonTap}
                    disabled={deleting || !canSubmitDelete}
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
              </form>
            )}
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
