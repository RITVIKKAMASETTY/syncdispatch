// Vercel Edge Function: forwards /api/* to the backend running on the presenter's laptop.
// ../share.sh opens a Cloudflare tunnel to the laptop and stores its URL in Upstash Redis under
// hs:backend-url; this reads it on each request. GET /api/_backend returns that URL, so the page
// can open its WebSocket on the tunnel directly (Vercel cannot forward WebSockets).
// Env (Vercel project settings): UPSTASH_REDIS_REST_URL, UPSTASH_REDIS_REST_TOKEN.
export const config = { runtime: "edge" };

const OFFLINE = "The demo backend is offline right now (it runs on the presenter's laptop). Try again later.";
const HOP = ["host", "connection", "content-length", "content-encoding", "transfer-encoding", "keep-alive", "upgrade"];

async function backendUrl(): Promise<string | null> {
  const base = process.env.UPSTASH_REDIS_REST_URL, token = process.env.UPSTASH_REDIS_REST_TOKEN;
  if (!base || !token) return null;
  try {
    const r = await fetch(`${base}/get/hs:backend-url`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
    const url = ((await r.json()) as { result?: string | null }).result;
    return url && /^https:\/\/[a-z0-9-]+\.trycloudflare\.com$/.test(url) ? url : null;
  } catch {
    return null;
  }
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", "cache-control": "no-store" } });

export default async function handler(req: Request): Promise<Response> {
  const url = new URL(req.url);
  const path = url.searchParams.get("p") ?? "";
  url.searchParams.delete("p");
  const base = await backendUrl();
  if (path === "_backend") return json({ url: base });
  if (!base) return json({ detail: OFFLINE }, 503);

  const headers = new Headers(req.headers);
  for (const h of HOP) headers.delete(h);
  const method = req.method.toUpperCase();
  try {
    const r = await fetch(`${base}/api/${path}${url.search}`, {
      method, headers, redirect: "manual",
      body: method === "GET" || method === "HEAD" ? undefined : await req.arrayBuffer(),
    });
    const out = new Headers(r.headers);
    for (const h of HOP) out.delete(h);
    return new Response(r.body, { status: r.status, headers: out });
  } catch {
    return json({ detail: OFFLINE }, 503);
  }
}
