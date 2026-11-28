export function Skeleton({ lines = 1, className = "" }: { lines?: number; className?: string }) {
  return (
    <div aria-hidden="true" className={`flex flex-col gap-2 ${className}`}>
      {Array.from({ length: lines }, (_, i) => (
        <div key={i} className="h-4 animate-pulse rounded-lg bg-line motion-reduce:animate-none" />
      ))}
    </div>
  );
}

/** Cards standing in for a list's cards while it loads. */
export function SkeletonCards({ count = 3 }: { count?: number }) {
  return (
    <div aria-hidden="true" data-testid="skeleton-cards" className="flex flex-col gap-2">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="rounded-[var(--radius-ctl)] border border-line bg-surface p-3">
          <Skeleton lines={2} />
        </div>
      ))}
    </div>
  );
}
