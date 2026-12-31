"use client";

interface SkeletonBlockProps {
  className?: string;
}

export function SkeletonBlock({ className = "" }: SkeletonBlockProps) {
  return (
    <div
      aria-hidden="true"
      className={`skeleton-shimmer rounded-lg ${className}`}
    />
  );
}

export function AuthSkeleton() {
  return (
    <div
      role="status"
      aria-label="Verifying session"
      className="flex min-h-screen flex-col items-center justify-center gap-6 bg-canvas px-4"
    >
      <SkeletonBlock className="h-20 w-20 rounded-full" />
      <div className="w-full max-w-md space-y-4 rounded-2xl border border-border-subtle bg-surface p-6 shadow-sm">
        <SkeletonBlock className="mx-auto h-5 w-44" />
        <SkeletonBlock className="mx-auto h-3.5 w-64" />
        <div className="space-y-3 pt-2">
          <SkeletonBlock className="h-10 w-full rounded-xl" />
          <SkeletonBlock className="h-10 w-full rounded-xl" />
          <SkeletonBlock className="h-10 w-full rounded-xl" />
        </div>
      </div>
      <span className="sr-only">Loading...</span>
    </div>
  );
}

export function GraphCanvasSkeleton({ label = "Loading concept graph..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-label={label}
      className="relative flex h-full w-full flex-col items-center justify-center overflow-hidden bg-canvas p-8"
      style={{
        backgroundImage: "radial-gradient(var(--canvas-dot) 1px, transparent 1px)",
        backgroundSize: "22px 22px",
      }}
    >
      {/* Top-left control bar placeholder */}
      <div className="absolute left-4 top-4 flex items-center gap-2">
        <SkeletonBlock className="h-9 w-64 rounded-xl" />
        <SkeletonBlock className="h-9 w-36 rounded-xl" />
      </div>

      {/* Neutral geometric DAG silhouette */}
      <div className="flex flex-col items-center gap-10">
        <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
        <div className="flex flex-wrap items-center justify-center gap-8">
          <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
          <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
        </div>
        <div className="hidden flex-wrap items-center justify-center gap-8 sm:flex">
          <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
          <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
          <SkeletonBlock className="h-24 w-60 rounded-xl border border-border-subtle" />
        </div>
      </div>

      <p className="mt-8 rounded-full border border-border-subtle bg-surface/90 px-3.5 py-1.5 text-xs font-medium text-muted shadow-xs backdrop-blur">
        {label}
      </p>
    </div>
  );
}

export function NotesSkeleton() {
  return (
    <div
      role="status"
      aria-label="Building simplified notes"
      className="space-y-4 rounded-xl border border-border-subtle bg-surface p-5"
    >
      <SkeletonBlock className="h-5 w-2/5" />
      <div className="space-y-2.5">
        <SkeletonBlock className="h-3.5 w-full" />
        <SkeletonBlock className="h-3.5 w-11/12" />
        <SkeletonBlock className="h-3.5 w-4/5" />
      </div>
      <SkeletonBlock className="h-16 w-full rounded-xl" />
      <div className="space-y-2.5">
        <SkeletonBlock className="h-3.5 w-full" />
        <SkeletonBlock className="h-3.5 w-3/4" />
      </div>
      <span className="sr-only">Loading notes...</span>
    </div>
  );
}

export function QuestionSkeleton({ label = "Loading practice question..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-label={label}
      className="space-y-5"
    >
      <div className="space-y-2 rounded-xl border border-border-subtle bg-surface p-4">
        <SkeletonBlock className="h-3 w-28" />
        <SkeletonBlock className="h-5 w-48" />
      </div>
      <div className="space-y-2.5">
        <SkeletonBlock className="h-4 w-full" />
        <SkeletonBlock className="h-4 w-5/6" />
      </div>
      <div className="space-y-2.5">
        <SkeletonBlock className="h-12 w-full rounded-xl" />
        <SkeletonBlock className="h-12 w-full rounded-xl" />
        <SkeletonBlock className="h-12 w-full rounded-xl" />
        <SkeletonBlock className="h-12 w-full rounded-xl" />
      </div>
      <p className="text-center text-xs text-muted">{label}</p>
    </div>
  );
}
