function _defaultApiBase() {
  // Local dev default. For Cloud Run, we bake VITE_API_BASE at build time.
  return "http://localhost:8000";
}

export const API_BASE = (import.meta.env.VITE_API_BASE || _defaultApiBase()).replace(/\/+$/, "");

export const WS_BASE =
  (import.meta.env.VITE_BACKEND_WS_URL || "").trim() ||
  API_BASE.replace(/^http:/, "ws:").replace(/^https:/, "wss:") + "/ws";

