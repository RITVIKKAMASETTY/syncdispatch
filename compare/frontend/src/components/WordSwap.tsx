import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { reducedMotion } from "../lib/motion";

/** One word in a headline that keeps changing. The space it takes glides to fit each new word. Screen readers hear only the first word. */
export default function WordSwap({ words, every = 2200 }: { words: string[]; every?: number }) {
  const [i, setI] = useState(0);
  const [w, setW] = useState<number>();
  const word = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (reducedMotion()) return;
    const t = setInterval(() => setI((n) => n + 1), every);
    return () => clearInterval(t);
  }, [every]);
  useLayoutEffect(() => {
    const fit = () => setW(word.current?.offsetWidth);
    fit();
    document.fonts?.ready.then(fit);
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [i]);
  return (
    <>
      <span className="sr-only">{words[0]}</span>
      <span aria-hidden="true" className="word-swap" style={{ width: w }}>
        {i > 0 && <span key={`out${i}`} className="word-out">{words[(i - 1) % words.length]}</span>}
        <span key={i} ref={word} className={i > 0 ? "word-in" : "inline-block"}>{words[i % words.length]}</span>
      </span>
    </>
  );
}
