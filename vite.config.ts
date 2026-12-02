import { fileURLToPath } from "node:url";
import { defineConfig, type Plugin, type ProxyOptions } from "vite";
import react from "@vitejs/plugin-react";

const port = Number(process.env.WORKBENCH_PORT || "19065");
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("WORKBENCH_PORT must be an integer between 1 and 65535");
}
const target = `http://127.0.0.1:${port}`;
const proxy: ProxyOptions = {
  target,
  changeOrigin: true,
  configure(server) {
    const normalize = (request: import("node:http").ClientRequest, incoming: import("node:http").IncomingMessage) => {
      const { origin, host } = incoming.headers;
      if (incoming.headers["sec-fetch-site"] === "cross-site" || (origin && origin !== `http://${host}`)) {
        request.destroy(new Error("Workbench developer proxy requires a same-origin request"));
        return;
      }
      request.setHeader("Origin", target);
    };
    server.on("proxyReq", normalize);
    server.on("proxyReqWs", normalize);
  },
};

const csrf: Plugin = {
    name: "workbench-csrf",
    apply: "serve",
    async transformIndexHtml() {
      try {
        const response = await fetch(target, { signal: AbortSignal.timeout(2000) });
        if (!response.ok) return;
        const token = (await response.text()).match(/<meta name="workbench-csrf" content="([a-zA-Z0-9_-]+)">/)?.[1];
        if (token) return [{ tag: "meta", attrs: { name: "workbench-csrf", content: token }, injectTo: "head" }];
      } catch {
        // Keep HMR available while the local backend is starting.
      }
    },
};

export default defineConfig(({ command }) => ({
  base: command === "build" ? "/dist/" : "/",
  appType: "mpa",
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) }, preserveSymlinks: true },
  server: { host: "127.0.0.1", cors: false, proxy: { "/api": proxy, "/ws": { ...proxy, ws: true } } },
  build: { outDir: "workbench/static/dist", emptyOutDir: true },
  plugins: [react(), csrf],
}));
