import { useEffect, useState } from "react";
import QRCode from "qrcode";
import { Smartphone, X } from "lucide-react";
import { api } from "../api";
import { usePresence } from "../lib/motion";
import type { Playback } from "../lib/playback";

/**
 * "Follow on your phone": a QR code for /m/<run>. Opening it turns on screen sync here, so the phone
 * and this screen share one clock (WebSocket + Redis): play on either one and both move.
 */
export default function PhoneQR({ runId, pb, compact = false }: { runId: string; pb: Playback; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const [share, setShare] = useState<{ url: string | null; kind: "public" | "lan" } | null>(null);
  const [svg, setSvg] = useState("");
  const pres = usePresence(open, 320);
  const local = /^(localhost|127\.|\[::1\])/.test(location.hostname);
  const base = !local ? location.origin : share?.url ?? null;
  const link = base ? `${base}/m/${runId}` : null;

  useEffect(() => {
    if (!open) return;
    if (local) api.share().then(setShare).catch(() => setShare({ url: null, kind: "lan" }));
    if (!pb.sync) pb.toggleSync?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  useEffect(() => {
    if (!link) return;
    QRCode.toString(link, { type: "svg", margin: 0, errorCorrectionLevel: "M", color: { dark: "#1d1d1f", light: "#0000" } }).then(setSvg);
  }, [link]);

  const phones = Math.max(0, pb.viewers - 1);
  return (
    <>
      <button onClick={() => setOpen(true)} title="Scan to follow this order live on a phone"
        className="btn-soft h-9 px-3.5 text-sm"><Smartphone size={15} />{!compact && " Follow on phone"}</button>
      {pres.mounted && (
        <div data-state={pres.state} className="backdrop fixed inset-0 z-[3000] grid place-items-center bg-fg/30 p-4" onClick={() => setOpen(false)}>
          <div data-state={pres.state} className="dialog glass relative w-full max-w-sm rounded-[32px] p-6 text-center" onClick={(e) => e.stopPropagation()}>
            <button onClick={() => setOpen(false)} aria-label="Close" className="absolute top-4 right-4 grid h-8 w-8 place-items-center rounded-full bg-fg/5 hover:bg-fg/10"><X size={16} /></button>
            <p className="text-xl font-semibold tracking-tight">Follow on your phone</p>
            <p className="mt-1 text-sm text-fg/55">Scan with the camera. The phone and this screen share one clock.</p>
            <div className="mx-auto mt-5 grid aspect-square w-60 place-items-center rounded-[24px] bg-white p-4 shadow-[0_0_0_1px_rgba(0,0,0,.06),0_20px_40px_-20px_rgba(0,0,0,.25)]">
              {svg ? <div className="qr-in h-full w-full [&>svg]:h-full [&>svg]:w-full" dangerouslySetInnerHTML={{ __html: svg }} />
                : <div className="h-full w-full animate-pulse rounded-xl bg-fg/5" />}
            </div>
            <p className="mt-4 truncate font-mono text-xs text-fg/50">{link ?? "Finding an address phones can reach…"}</p>
            {share?.kind === "lan" && local && (
              <p className="mt-2 rounded-2xl bg-[#fff4e5] px-3 py-2 text-left text-xs text-[#8a4b00]">
                This is the laptop's Wi-Fi address: the phone must be on the same network. For any network, run <b>./share.sh</b> to get a public link.
              </p>
            )}
            <div className={`mt-4 inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-sm transition-colors duration-500 ${phones ? "bg-[#e7f8ee] text-[#1a7f43]" : "bg-fg/5 text-fg/55"}`}>
              <span className={`relative h-2 w-2 rounded-full ${phones ? "bg-[#30d158]" : "bg-fg/30"}`}>{phones > 0 && <span className="pulse absolute inset-0 rounded-full text-[#30d158]/50" />}</span>
              {phones ? `${phones} phone${phones > 1 ? "s" : ""} connected` : pb.sync ? "Waiting for a phone…" : "Connecting…"}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
