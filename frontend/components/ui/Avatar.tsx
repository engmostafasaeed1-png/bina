const COLOURS = ["#0f2430", "#2b59e8", "#5e7480", "#1f6b43", "#8a5a00", "#a8301d"];

function hash(name: string): number {
  let h = 0;
  for (const ch of name) h = (h * 31 + (ch.codePointAt(0) ?? 0)) >>> 0;
  return h;
}

function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const letters =
    words.length >= 2
      ? Array.from(words[0])[0] + Array.from(words[1])[0]
      : Array.from(words[0] ?? "")
          .slice(0, 2)
          .join("");
  return letters.toUpperCase();
}

export function Avatar({ name, size = 32 }: { name: string; size?: number }) {
  return (
    <span
      role="img"
      aria-label={name}
      title={name}
      className="inline-flex flex-none items-center justify-center rounded-full font-semibold text-white"
      style={{
        width: size,
        height: size,
        fontSize: Math.round(size * 0.38),
        backgroundColor: COLOURS[hash(name) % COLOURS.length],
      }}
    >
      {initials(name)}
    </span>
  );
}
