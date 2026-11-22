type Props = { height?: number };

/** Decorative hazard stripe: 45 degree bands of safety yellow and ink, 14px each. */
export function HazardBand({ height = 6 }: Props) {
  return (
    <div
      aria-hidden="true"
      style={{
        height,
        backgroundImage:
          "repeating-linear-gradient(45deg, var(--color-safety) 0 14px, var(--color-ink) 14px 28px)",
      }}
    />
  );
}
