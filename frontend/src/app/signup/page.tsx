"use client";

import { motion } from "framer-motion";
import { Loader2 } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { AuthCard } from "@/components/AuthCard";
import { OrbitalLoader } from "@/components/OrbitalLoader";
import { ApiError, getCurrentUser, registerUser } from "@/lib/api";
import { getAuthToken, setAuthToken } from "@/lib/auth";
import { buttonTap } from "@/lib/motion";

export default function SignupPage() {
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [checkingSession, setCheckingSession] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const token = getAuthToken();
    if (!token) {
      setCheckingSession(false);
      return;
    }
    let cancelled = false;
    getCurrentUser()
      .then(() => {
        if (!cancelled) {
          router.replace("/");
        }
      })
      .catch(() => {
        if (!cancelled) {
          setCheckingSession(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const res = await registerUser({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
      });
      setAuthToken(res.access_token);
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError(err instanceof Error ? err.message : "Account creation failed.");
      }
    } finally {
      setSubmitting(false);
    }
  }

  if (checkingSession) {
    return (
      <OrbitalLoader variant="page" message="Checking your session..." />
    );
  }

  return (
    <AuthCard
      title="Create your account"
      subtitle="Upload a PDF to get a visual topic map, simple notes, and practice questions."
      footer={
        <>
          Already have an account?{" "}
          <Link
            href="/login"
            className="font-medium text-accent-text transition hover:underline"
          >
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
        {error && (
          <div
            role="alert"
            className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
          >
            {error}
          </div>
        )}

        <div className="space-y-1.5">
          <label
            htmlFor="signup-name"
            className="block text-xs font-medium text-secondary"
          >
            Full Name
          </label>
          <input
            id="signup-name"
            type="text"
            autoComplete="name"
            required
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            placeholder="Alex Rivera"
            className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2.5 text-sm text-primary placeholder:text-muted/70 transition focus:border-accent focus:outline-none"
          />
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="signup-email"
            className="block text-xs font-medium text-secondary"
          >
            Email
          </label>
          <input
            id="signup-email"
            type="email"
            autoComplete="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="you@example.com"
            className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2.5 text-sm text-primary placeholder:text-muted/70 transition focus:border-accent focus:outline-none"
          />
        </div>

        <div className="space-y-1.5">
          <label
            htmlFor="signup-password"
            className="block text-xs font-medium text-secondary"
          >
            Password
          </label>
          <input
            id="signup-password"
            type="password"
            autoComplete="new-password"
            required
            minLength={8}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="At least 8 characters"
            className="w-full rounded-xl border border-border-strong bg-subtle px-3.5 py-2.5 text-sm text-primary placeholder:text-muted/70 transition focus:border-accent focus:outline-none"
          />
        </div>

        <motion.button
          type="submit"
          whileTap={buttonTap}
          disabled={submitting}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 py-2.5 text-sm font-semibold text-accent-fg transition hover:bg-accent-hover disabled:cursor-not-allowed disabled:opacity-60"
        >
          {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
          {submitting ? "Creating account..." : "Create Account"}
        </motion.button>

        <div className="relative py-1">
          <div className="absolute inset-0 flex items-center">
            <div className="w-full border-t border-border-subtle" />
          </div>
          <div className="relative flex justify-center text-[11px] uppercase tracking-wider">
            <span className="bg-surface px-2 text-muted">or</span>
          </div>
        </div>

        <Link
          href="/explore"
          className="flex w-full items-center justify-center rounded-xl border border-border-subtle bg-subtle px-4 py-2.5 text-sm font-medium text-secondary transition hover:border-accent-border hover:bg-hover hover:text-primary"
        >
          Try as Guest (No Sign-Up)
        </Link>
      </form>
    </AuthCard>
  );
}
