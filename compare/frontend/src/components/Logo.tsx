/** The HyperSpeed mark: a forward-leaning H whose crossbar trails back like a speed line. */
export default function Logo({ size = 40, className = "" }: { size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} className={`shrink-0 ${className}`} aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="var(--color-hs)" />
      <path d="M15 8 12 24M24 8 21 24M6 16h16.5" fill="none" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" />
    </svg>
  );
}
