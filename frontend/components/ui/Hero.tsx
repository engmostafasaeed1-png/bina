import type { ReactNode } from "react";

export function Hero({
  title,
  tags,
  description,
  figures,
}: {
  title: string;
  tags?: ReactNode;
  description?: string;
  figures: { label: string; value: string }[];
}) {
  return (
    <section className="mb-6 flex min-h-[220px] flex-col justify-end gap-3 overflow-hidden rounded-[var(--radius-hero)] bg-[linear-gradient(100deg,#2b59e8_0%,#2f6fe0_45%,#0e7f8f_100%)] rtl:bg-[linear-gradient(260deg,#2b59e8_0%,#2f6fe0_45%,#0e7f8f_100%)] p-8 text-white">
      {tags ? <div className="flex flex-wrap items-center gap-2">{tags}</div> : null}
      <h1
        title={title}
        className="font-display line-clamp-2 text-3xl font-semibold leading-tight"
        style={{ viewTransitionName: "page-title" }}
      >
        {title}
      </h1>
      {description ? <p className="max-w-prose text-white">{description}</p> : null}
      {figures.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {figures.map((f) => (
            <div
              key={f.label}
              className="inline-flex flex-col rounded-[14px] bg-ink/25 px-3.5 py-2 backdrop-blur-sm"
            >
              <span className="text-xs text-white">{f.label}</span>
              <span className="font-display text-lg font-semibold tabular-nums">{f.value}</span>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}
