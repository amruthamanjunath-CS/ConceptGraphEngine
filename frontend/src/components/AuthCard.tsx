"use client";

import { GoogleLogin, type CredentialResponse } from "@react-oauth/google";
import { motion } from "framer-motion";
import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, googleLogin } from "@/lib/api";
import { setAuthToken } from "@/lib/auth";
import { getPublicGoogleClientId } from "@/lib/env";
import { EASE_OUT } from "@/lib/motion";
import { OrbitalCore } from "./OrbitalCore";
import { useTheme } from "./ThemeProvider";
import { ThemeToggle } from "./ThemeToggle";

interface AuthCardProps {
  title: string;
  subtitle: string;
  children: ReactNode;
  footer: ReactNode;
}

export function AuthCard({ title, subtitle, children, footer }: AuthCardProps) {
  const router = useRouter();
  const { isDark } = useTheme();
  const googleClientId = getPublicGoogleClientId();
  const googleWrapRef = useRef<HTMLDivElement>(null);
  const [googleButtonWidth, setGoogleButtonWidth] = useState<number>(352);
  const [googleSubmitting, setGoogleSubmitting] = useState(false);
  const [googleError, setGoogleError] = useState<string | null>(null);

  useEffect(() => {
    if (!googleClientId || !googleWrapRef.current) {
      return;
    }
    const element = googleWrapRef.current;
    const updateWidth = () => {
      const measured = Math.floor(element.getBoundingClientRect().width);
      if (measured > 0) {
        setGoogleButtonWidth(Math.min(Math.max(measured, 200), 400));
      }
    };
    updateWidth();
    if (typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver(updateWidth);
    observer.observe(element);
    return () => observer.disconnect();
  }, [googleClientId]);

  async function handleGoogleSuccess(response: CredentialResponse) {
    const credential = response.credential?.trim();
    if (!credential) {
      setGoogleError("Google did not return a valid sign-in token.");
      return;
    }
    setGoogleError(null);
    setGoogleSubmitting(true);
    try {
      const res = await googleLogin(credential);
      setAuthToken(res.access_token);
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiError) {
        setGoogleError(err.message);
      } else {
        setGoogleError(
          err instanceof Error ? err.message : "Google sign-in failed."
        );
      }
    } finally {
      setGoogleSubmitting(false);
    }
  }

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
          {googleClientId && (
            <div className="mb-4 space-y-3">
              {googleError && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-border bg-rose-soft px-3.5 py-2.5 text-sm text-rose-text"
                >
                  {googleError}
                </div>
              )}

              <div
                ref={googleWrapRef}
                className="relative flex min-h-[40px] w-full items-center justify-center overflow-hidden rounded-lg"
              >
                {googleSubmitting ? (
                  <div className="flex h-[40px] w-full items-center justify-center gap-2 rounded-lg border border-border-subtle bg-subtle text-sm font-medium text-secondary">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    Signing in with Google...
                  </div>
                ) : (
                  <GoogleLogin
                    key={isDark ? "dark" : "light"}
                    onSuccess={(cred) => void handleGoogleSuccess(cred)}
                    onError={() =>
                      setGoogleError("Google sign-in was cancelled or failed.")
                    }
                    theme={isDark ? "filled_black" : "outline"}
                    size="large"
                    shape="rectangular"
                    text="continue_with"
                    width={googleButtonWidth}
                  />
                )}
              </div>

              <div className="relative py-1">
                <div className="absolute inset-0 flex items-center">
                  <div className="w-full border-t border-border-subtle" />
                </div>
                <div className="relative flex justify-center text-[11px] uppercase tracking-wider">
                  <span className="bg-surface px-2 text-muted">
                    or continue with email
                  </span>
                </div>
              </div>
            </div>
          )}

          {children}
        </div>

        <div className="text-center text-sm text-muted">{footer}</div>
      </motion.div>
    </div>
  );
}
