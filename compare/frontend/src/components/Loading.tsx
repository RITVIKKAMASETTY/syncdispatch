export default function Loading({ error, dark = true }: { error?: string | null; dark?: boolean }) {
  return (
    <div className={`grid h-full min-h-[60vh] place-items-center ${dark ? "dark-app" : ""}`}>
      <div className="text-center">
        {error ? <p className="text-red-400">Could not load: {error}</p> : (
          <>
            <div className="cube-wrap mx-auto mb-5">
              <div className="cube">{Array.from({ length: 6 }, (_, i) => <span key={i} />)}</div>
            </div>
            <p className="opacity-70">Loading simulation…</p>
          </>
        )}
      </div>
    </div>
  );
}
