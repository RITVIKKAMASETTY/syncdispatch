/** The SyncDispatch mark: a grocery bag (the order) with two arrows circling on it (everything kept in step). */
export default function Logo({ size = 40, className = "" }: { size?: number; className?: string }) {
  return (
    <svg viewBox="0 0 32 32" width={size} height={size} className={`shrink-0 ${className}`} aria-hidden="true">
      <rect width="32" height="32" rx="9" fill="#2468e8" />
      <path d="M12 11V9.5a4 4 0 0 1 8 0V11" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" />
      <path d="M8.3 10.5h15.4a1.3 1.3 0 0 1 1.3 1.4l-1.1 13.6a2.3 2.3 0 0 1-2.3 2.1H10.4a2.3 2.3 0 0 1-2.3-2.1L7 11.9a1.3 1.3 0 0 1 1.3-1.4z" fill="#fff" />
      <g fill="none" stroke="#2468e8" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
        <path d="M11.6 18.2a4.6 4.6 0 0 1 8-2.3M20 13.4v2.9h-2.9" />
        <path d="M20.4 19.8a4.6 4.6 0 0 1-8 2.3M12 24.6v-2.9h2.9" />
      </g>
    </svg>
  );
}
