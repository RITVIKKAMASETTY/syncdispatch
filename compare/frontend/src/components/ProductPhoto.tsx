import { useState } from "react";

/**
 * Real product photo from /products/<sku>.jpg (see public/products/credits.json for sources and licences).
 * Falls back to the product's emoji when there is no photo for that SKU (e.g. a company's own catalogue).
 */
export default function ProductPhoto({ sku, emoji, alt, className = "", emojiClass = "text-5xl" }: {
  sku: string; emoji: string; alt: string; className?: string; emojiClass?: string;
}) {
  const [failed, setFailed] = useState(false);
  if (failed) return <div className={`grid place-items-center ${className}`}><span className={emojiClass}>{emoji}</span></div>;
  return <img src={`/products/${sku}.jpg`} alt={alt} loading="lazy" draggable={false} onError={() => setFailed(true)}
    className={`object-cover ${className}`} />;
}

/** A wavy "sticker" disc (sinusoidal radius) used behind photos and badges. */
export function Scallop({ color, bumps = 14, depth = 0.06, className = "" }: { color: string; bumps?: number; depth?: number; className?: string }) {
  const pts: string[] = [];
  for (let i = 0; i <= 180; i++) {
    const t = (i / 180) * Math.PI * 2;
    const r = 50 * (1 - depth) + 50 * depth * Math.cos(bumps * t);
    pts.push(`${(50 + r * Math.cos(t)).toFixed(2)},${(50 + r * Math.sin(t)).toFixed(2)}`);
  }
  return (
    <svg viewBox="0 0 100 100" className={className} aria-hidden="true">
      <polygon points={pts.join(" ")} fill={color} />
    </svg>
  );
}
