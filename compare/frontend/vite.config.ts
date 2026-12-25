import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const api = { "/api": { target: process.env.API_URL ?? "http://127.0.0.1:8100", ws: true } };
// phones reach the app through a tunnel (./share.sh) or the laptop's Wi-Fi address
const allowedHosts = [".trycloudflare.com", ".ngrok-free.app", ".ngrok.app", ".ngrok.io", "localhost"];

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5180, proxy: api, allowedHosts },
  preview: { port: 5181, proxy: api, allowedHosts },
});
