// 프런트(이 서비스)와 API(Flask, python -m agent.cli web)는 별개 프로세스다.
// 개발·미리보기 서버는 /api 를 Flask 로 프록시한다 — 브라우저 입장에서는 같은 출처라
// CORS 설정 없이 동작하고, SSE 스트림도 그대로 흐른다.
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.API_TARGET || "http://127.0.0.1:8787";
  const proxy = { "/api": { target, changeOrigin: false } };
  return {
    plugins: [react()],
    server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy },
    preview: { host: "127.0.0.1", port: 4173, strictPort: true, proxy },
  };
});
