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
