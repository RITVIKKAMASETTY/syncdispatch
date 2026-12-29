import { Component, Suspense, type ReactNode } from "react";
import { useInView } from "../lib/motion";

/** Loads a 3D scene only when it is near the screen, and shows a note instead of crashing where 3D is unavailable. */
class Guard extends Component<{ children: ReactNode }, { bad: boolean }> {
  state = { bad: false };
  static getDerivedStateFromError() { return { bad: true }; }
  render() { return this.state.bad ? <p className="grid h-full place-items-center p-6 text-center text-sm text-muted">This 3D view needs WebGL, which is switched off in this browser.</p> : this.props.children; }
}
export default function Safe3D({ children, className = "" }: { children: ReactNode; className?: string }) {
  const [ref, near] = useInView<HTMLDivElement>("300px 0px 300px 0px");
  return (
    <div ref={ref} className={className}>
      {near && <Guard><Suspense fallback={<p className="grid h-full place-items-center text-sm text-muted">Stacking the shelves…</p>}>{children}</Suspense></Guard>}
    </div>
  );
}
