/** The SyncDispatch mark: two arrows passing each other, orders going out and riders coming back. */
export default function Logo({ size = 40, className = "" }: { size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} className={`shrink-0 ${className}`} aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="var(--color-hs)" />
      <path d="M8 12.5h15.5M19 8l4.5 4.5M24 19.5H8.500M13 24l-4.500-4.500" fill="none" stroke="#fff" strokeWidth="3.2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
