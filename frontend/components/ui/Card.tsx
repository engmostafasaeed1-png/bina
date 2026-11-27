import type { ReactNode } from "react";

export function Card({ className = "", children }: { className?: string; children: ReactNode }) {
  return (
    <div className={`rounded-[var(--radius-card)] border border-line bg-surface ${className}`}>
      {children}
    </div>
  );
}
