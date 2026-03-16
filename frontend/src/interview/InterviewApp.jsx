import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import "../App.css";
import CodingPanel from "./CodingPanel.jsx";
import { API_BASE, WS_BASE } from "../config.js";

const ArchitectureBoard = lazy(() => import("./ArchitectureBoard.jsx"));
const BACKEND_WS_URL = WS_BASE;
const INPUT_SAMPLE_RATE = 16000; // must match backend/gemini_live.py input_sample_rate
const OUTPUT_SAMPLE_RATE = 24000; // typical Gemini native audio output rate

export default function InterviewApp({ sessionId }) {
  const videoRef = useRef(null);
  const wsRef = useRef(null);
  const micCtxRef = useRef(null);
  const micSourceRef = useRef(null);
  const micProcessorRef = useRef(null);
  const outCtxRef = useRef(null);
  const outAnalyserRef = useRef(null);
  const outGainRef = useRef(null);
  const outNextTimeRef = useRef(0);
  const outQueueRef = useRef([]);
  const outPlayingRef = useRef(false);

  const [screenStream, setScreenStream] = useState(null);
  const [micStream, setMicStream] = useState(null);
  const [wsState, setWsState] = useState("disconnected"); // disconnected | connecting | connected | error
  const [lastError, setLastError] = useState("");
  const [chatInput, setChatInput] = useState("");
  const [events, setEvents] = useState([]);
  const [grounding, setGrounding] = useState([]);
  const [decision, setDecision] = useState(null);
  const [codingOpen, setCodingOpen] = useState(false);
  const [codingConfig, setCodingConfig] = useState(null);
  const [boardOpen, setBoardOpen] = useState(false);
  const [boardPrompt, setBoardPrompt] = useState("");
  const [boardOrigin, setBoardOrigin] = useState("manual"); // manual | auto
  const [outputAudioReady, setOutputAudioReady] = useState(false);
  const [finalizing, setFinalizing] = useState(false);
  const [finalReport, setFinalReport] = useState(null);
  const [agentState, setAgentState] = useState("idle"); // idle | listening | speaking
  const [aiVolume, setAiVolume] = useState(0); // 0..1 derived from analyser
  const [isSettingsOpen, setIsSettingsOpen] = useState(false);
  // (demo mode removed)
  const [adminEmail, setAdminEmail] = useState(() => {
    try {
      return window.localStorage.getItem("omniloop_admin_email") || "fancybeardarmies@gmail.com";
    } catch {
      return "fancybeardarmies@gmail.com";
    }
  });
  const [theme, setTheme] = useState(() => {
    try {
      return window.localStorage.getItem("omniloop_theme") || "dark";
    } catch {
      return "dark";
    }
  });
  const [avatarId, setAvatarId] = useState(() => {
    try {
      return window.localStorage.getItem("omniloop_avatar") || "orb";
    } catch {
      return "orb";
    }
  });

  const isSharing = Boolean(screenStream);
  const isMicOn = Boolean(micStream);

  const wsUrl = useMemo(() => {
    if (!sessionId) return BACKEND_WS_URL;
    const qs = new URLSearchParams({ session_id: sessionId });
    return `${BACKEND_WS_URL}?${qs.toString()}`;
  }, [sessionId]);

  useEffect(() => {
    try {
      document.documentElement.dataset.theme = theme;
      window.localStorage.setItem("omniloop_theme", theme);
    } catch {
      void 0;
    }
  }, [theme]);

  useEffect(() => {
    try {
      window.localStorage.setItem("omniloop_avatar", avatarId);
    } catch {
      void 0;
    }
  }, [avatarId]);

  useEffect(() => {
    try {
      window.localStorage.setItem("omniloop_admin_email", adminEmail);
    } catch {
      void 0;
    }
  }, [adminEmail]);

  useEffect(() => {
    if (!isSettingsOpen) return;
    const onDown = (e) => {
      // close on outside click / escape
      if (e.type === "keydown" && e.key === "Escape") {
        setIsSettingsOpen(false);
        return;
      }
      if (e.type === "pointerdown") {
        const target = e.target;
        const menu = document.getElementById("omniloop-settings-menu");
        const btn = document.getElementById("omniloop-settings-btn");
        if (!menu || !btn) return;
        if (menu.contains(target) || btn.contains(target)) return;
        setIsSettingsOpen(false);
      }
    };
    window.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onDown);
    return () => {
      window.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onDown);
    };
  }, [isSettingsOpen]);

  const statusText = useMemo(() => {
    const parts = [];
    parts.push(`WS: ${wsState}`);
    parts.push(`Screen: ${isSharing ? "on" : "off"}`);
    parts.push(`Mic: ${isMicOn ? "on" : "off"}`);
    return parts.join(" • ");
  }, [isMicOn, isSharing, wsState]);

  const ensureOutputAudio = async () => {
    if (outCtxRef.current) return outCtxRef.current;
    const ctx = new (window.AudioContext || window.webkitAudioContext)({
      sampleRate: OUTPUT_SAMPLE_RATE,
    });
    outCtxRef.current = ctx;

    // Route: source -> analyser -> gain -> destination
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 1024;
    analyser.smoothingTimeConstant = 0.82;
    outAnalyserRef.current = analyser;

    const gain = ctx.createGain();
    gain.gain.value = 1.0;
    outGainRef.current = gain;

    analyser.connect(gain);
    gain.connect(ctx.destination);

    setOutputAudioReady(true);
    outNextTimeRef.current = ctx.currentTime;
    return ctx;
  };

  const enqueuePcmForPlayback = async (arrayBuffer) => {
    const ctx = await ensureOutputAudio();
    // Ensure playback is allowed (needs user gesture at least once)
    if (ctx.state === "suspended") {
      try {
        await ctx.resume();
      } catch {
        void 0;
      }
    }
    outQueueRef.current.push(arrayBuffer);
    if (!outPlayingRef.current) {
      outPlayingRef.current = true;
      pumpPlaybackQueue();
    }
  };

  const pumpPlaybackQueue = () => {
    const ctx = outCtxRef.current;
    if (!ctx) return;

    const buf = outQueueRef.current.shift();
    if (!buf) {
      outPlayingRef.current = false;
      return;
    }

    const int16 = new Int16Array(buf);
    const audioBuffer = ctx.createBuffer(1, int16.length, OUTPUT_SAMPLE_RATE);
    const ch0 = audioBuffer.getChannelData(0);
    for (let i = 0; i < int16.length; i++) {
      ch0[i] = int16[i] / 32768;
    }

    const source = ctx.createBufferSource();
    source.buffer = audioBuffer;
    const analyser = outAnalyserRef.current;
    if (analyser) {
      source.connect(analyser);
    } else {
      source.connect(ctx.destination);
    }

    // Schedule sequential playback to avoid jitter.
    const now = ctx.currentTime;
    const startAt = Math.max(outNextTimeRef.current, now + 0.02);
    source.start(startAt);
    outNextTimeRef.current = startAt + audioBuffer.duration;

    source.onended = () => pumpPlaybackQueue();
  };

  // Audio analyser -> aiVolume + agentState
  useEffect(() => {
    if (!outputAudioReady) return;
    const analyser = outAnalyserRef.current;
    const ctx = outCtxRef.current;
    if (!analyser) return;

    const freq = new Uint8Array(analyser.frequencyBinCount);
    let lastVol = 0;
    let lastUiVol = 0;
    let lastUiTs = 0;
    let rafId = 0;
    let lastAgent = "idle";

    const tick = () => {
      analyser.getByteFrequencyData(freq);
      // average magnitude 0..255
      let sum = 0;
      for (let i = 0; i < freq.length; i++) sum += freq[i];
      const avg = sum / (freq.length || 1);

      // Normalize + light gating so silence becomes ~0.
      const raw = Math.min(1, Math.max(0, (avg - 6) / 90));
      lastVol = lastVol * 0.85 + raw * 0.15;

      // Update UI volume at ~20fps or when it changes meaningfully.
      const nowMs = performance.now();
      if (nowMs - lastUiTs > 50 || Math.abs(lastVol - lastUiVol) > 0.03) {
        lastUiTs = nowMs;
        lastUiVol = lastVol;
        setAiVolume(lastVol);
      }

      // Speaking if audio is currently scheduled/playing or volume is above a tiny threshold.
      const outputActive =
        outPlayingRef.current ||
        (ctx && ctx.currentTime < outNextTimeRef.current - 0.02);
      const speaking = outputActive && lastVol > 0.02;

      const nextAgent = speaking ? "speaking" : isMicOn ? "listening" : "idle";

      if (nextAgent !== lastAgent) {
        lastAgent = nextAgent;
        setAgentState(nextAgent);
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [outputAudioReady, isMicOn]);

  const connectWebSocket = async () => {
    if (wsRef.current && wsRef.current.readyState === WebSocket.OPEN) return;
    if (wsRef.current && wsRef.current.readyState === WebSocket.CONNECTING) return;

    setWsState("connecting");
    setLastError("");

    await new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl);
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      const timeoutId = window.setTimeout(() => {
        try {
          ws.close();
        } catch {
          void 0;
        }
        reject(new Error("WebSocket connect timeout (ws://localhost:8000/ws)"));
      }, 5000);

      ws.onopen = () => {
        window.clearTimeout(timeoutId);
        setWsState("connected");
        resolve();
      };

      ws.onclose = () => {
        window.clearTimeout(timeoutId);
        setWsState("disconnected");
      };

      ws.onerror = () => {
        window.clearTimeout(timeoutId);
        setWsState("error");
        reject(new Error("WebSocket connection error (check backend on :8000)"));
      };

      ws.onmessage = (evt) => {
        if (typeof evt.data === "string") {
          try {
            const data = JSON.parse(evt.data);
            if (data && typeof data === "object" && data.type === "grounding") {
              setGrounding((prev) =>
                [
                  {
                    ts: Date.now(),
                    source: data.source,
                    query: data.query,
                    snippets: data.snippets || [],
                  },
                ]
                  .concat(prev)
                  .slice(0, 20),
              );
            }
            if (data && typeof data === "object" && data.type === "decision_update") {
              setDecision(data.data || null);
            }
            if (data && typeof data === "object" && data.type === "ui_open_coding") {
              setCodingConfig({
                language: data.language || "python",
                prompt: data.prompt || "",
                starter_code: data.starter_code || "",
                tests: data.tests || "",
                time_limit_ms: data.time_limit_ms || 0,
              });
              setCodingOpen(true);
            }
            if (data && typeof data === "object" && data.type === "ui_open_architecture_board") {
              setBoardPrompt(data.prompt || "");
              setBoardOrigin("auto");
              setBoardOpen(true);
            }
            if (data && typeof data === "object" && data.type === "ui_close_architecture_board") {
              // Only auto-close if the board was opened by the model/auto-detect.
              setBoardOpen((prev) => (boardOrigin === "auto" ? false : prev));
            }
            if (data && typeof data === "object" && data.type === "tool_call") {
              // Fallback: also open IDE on tool_call name.
              if (data.name === "ui_open_coding") {
                const args = data.args || {};
                setCodingConfig({
                  language: args.language || "python",
                  prompt: args.prompt || "",
                  starter_code: args.starter_code || "",
                  tests: args.tests || "",
                  time_limit_ms: args.time_limit_ms || 0,
                });
                setCodingOpen(true);
              }
              if (data.name === "ui_open_architecture_board") {
                const args = data.args || {};
                setBoardPrompt(args.prompt || "");
                setBoardOrigin("auto");
                setBoardOpen(true);
              }
            }
            setEvents((prev) =>
              [{ ts: Date.now(), dir: "in", data }].concat(prev).slice(0, 50),
            );
          } catch {
            setEvents((prev) =>
              [{ ts: Date.now(), dir: "in", data: evt.data }]
                .concat(prev)
                .slice(0, 50),
            );
          }
        } else {
          if (evt.data instanceof ArrayBuffer) {
            enqueuePcmForPlayback(evt.data);
          } else if (evt.data instanceof Blob) {
            evt.data.arrayBuffer().then(enqueuePcmForPlayback);
          }
        }
      };
    });
  };

  const sendJson = (obj, opts = {}) => {
    const { silentLog = false } = opts || {};
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(obj));
    if (!silentLog) {
      setEvents((prev) =>
        [{ ts: Date.now(), dir: "out", data: obj }].concat(prev).slice(0, 50),
      );
    }
    return true;
  };

  const sendAudioChunk = (arrayBuffer) => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(arrayBuffer);
    return true;
  };

  const sendChat = () => {
    const text = chatInput.trim();
    if (!text) return;
    const ok = sendJson({ type: "text", text });
    if (!ok) setLastError("WebSocket not connected.");
    setChatInput("");
  };

  const sendCode = (language, code, tests = []) => {
    const ok = sendJson({ type: "code", language, code, tests });
    if (!ok) setLastError("WebSocket not connected.");
    return ok;
  };

  const sendImageB64 = useCallback((kind, b64, meta = {}) => {
    if (!b64) return false;
    const ok = sendJson(
      { type: "image", data: b64, kind, ...meta },
      { silentLog: true },
    );
    if (!ok) setLastError("WebSocket not connected.");
    return ok;
  }, []);

  const sendBoardUpdate = (payload) => {
    const ok = sendJson(payload, { silentLog: true });
    if (!ok) setLastError("WebSocket not connected.");
    return ok;
  };

  const floatTo16BitPCM = (float32Array) => {
    const out = new Int16Array(float32Array.length);
    for (let i = 0; i < float32Array.length; i++) {
      const s = Math.max(-1, Math.min(1, float32Array[i]));
      out[i] = s < 0 ? s * 32768 : s * 32767;
    }
    return out;
  };

  const downsampleBuffer = (buffer, inputRate, targetRate) => {
    if (targetRate === inputRate) return buffer;
    if (targetRate > inputRate) return buffer;
    const ratio = inputRate / targetRate;
    const newLength = Math.round(buffer.length / ratio);
    const result = new Float32Array(newLength);
    let offsetResult = 0;
    let offsetBuffer = 0;
    while (offsetResult < result.length) {
      const nextOffsetBuffer = Math.round((offsetResult + 1) * ratio);
      let accum = 0;
      let count = 0;
      for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
        accum += buffer[i];
        count++;
      }
      result[offsetResult] = count ? accum / count : 0;
      offsetResult++;
      offsetBuffer = nextOffsetBuffer;
    }
    return result;
  };

  const startMicStreaming = async (stream) => {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    micCtxRef.current = ctx;

    const src = ctx.createMediaStreamSource(stream);
    micSourceRef.current = src;

    const processor = ctx.createScriptProcessor(4096, 1, 1);
    micProcessorRef.current = processor;

    processor.onaudioprocess = (e) => {
      const inBuf = e.inputBuffer.getChannelData(0);
      const down = downsampleBuffer(inBuf, ctx.sampleRate, INPUT_SAMPLE_RATE);
      const pcm16 = floatTo16BitPCM(down);
      sendAudioChunk(pcm16.buffer);
    };

    src.connect(processor);
    processor.connect(ctx.destination);

    if (ctx.state === "suspended") {
      try {
        await ctx.resume();
      } catch {
        void 0;
      }
    }
  };

  const stopMicStreaming = () => {
    try {
      if (micProcessorRef.current) {
        micProcessorRef.current.disconnect();
        micProcessorRef.current.onaudioprocess = null;
      }
      if (micSourceRef.current) micSourceRef.current.disconnect();
      if (micCtxRef.current) micCtxRef.current.close();
    } catch {
      void 0;
    } finally {
      micProcessorRef.current = null;
      micSourceRef.current = null;
      micCtxRef.current = null;
    }
  };

  const stopOutputAudio = () => {
    try {
      outPlayingRef.current = false;
      outQueueRef.current = [];
      outNextTimeRef.current = 0;
      if (outGainRef.current) outGainRef.current.disconnect();
      if (outAnalyserRef.current) outAnalyserRef.current.disconnect();
      if (outCtxRef.current) outCtxRef.current.close();
    } catch {
      void 0;
    } finally {
      outGainRef.current = null;
      outAnalyserRef.current = null;
      outCtxRef.current = null;
      setOutputAudioReady(false);
      setAiVolume(0);
    }
  };

  const closeWebSocket = () => {
    const ws = wsRef.current;
    wsRef.current = null;
    if (!ws) return;
    try {
      ws.onopen = null;
      ws.onclose = null;
      ws.onerror = null;
      ws.onmessage = null;
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) ws.close();
    } catch {
      void 0;
    }
  };

  const stopAllMedia = () => {
    stopMicStreaming();
    if (screenStream) {
      for (const t of screenStream.getTracks()) t.stop();
      setScreenStream(null);
    }
    if (micStream) {
      for (const t of micStream.getTracks()) t.stop();
      setMicStream(null);
    }
    if (videoRef.current) {
      videoRef.current.srcObject = null;
    }
  };

  const teardownRealtime = () => {
    // Ensure user-initiated end closes everything immediately.
    try {
      closeWebSocket();
      stopAllMedia();
      stopOutputAudio();
    } finally {
      setAgentState("idle");
      setWsState("disconnected");
    }
  };

  const endInterview = async () => {
    if (!sessionId) {
      setLastError("Missing session_id. Start from Setup page.");
      return;
    }
    teardownRealtime();
    setFinalizing(true);
    setLastError("");
    try {
      const email = (adminEmail || "").trim();
      const body = email ? JSON.stringify({ admin_email: email }) : "";
      const res = await fetch(`${API_BASE}/api/session/${encodeURIComponent(sessionId)}/finalize`, {
        method: "POST",
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body || undefined,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data?.ok) {
        if (res.status === 404 && String(data?.detail || "").toLowerCase().includes("session not found")) {
          throw new Error(
            "Session not found on backend. This usually happens if the backend restarted (sessions are in-memory). Go back to Setup, create a new session, then run the interview again without restarting the backend before ending it.",
          );
        }
        throw new Error(data?.detail || data?.message || "Finalize failed.");
      }
      setFinalReport(data);
    } catch (e) {
      setLastError(e?.message || String(e));
    } finally {
      setFinalizing(false);
    }
  };

  const startInterview = () => {
    setLastError("");
    (async () => {
      try {
        const display = await navigator.mediaDevices.getDisplayMedia({
          video: { frameRate: { ideal: 1, max: 30 } },
          audio: false,
        });

        if (videoRef.current) {
          videoRef.current.srcObject = display;
          videoRef.current.play().catch(() => {});
        }

        const [videoTrack] = display.getVideoTracks();
        if (videoTrack) {
          videoTrack.addEventListener(
            "ended",
            () => {
              setScreenStream(null);
              if (videoRef.current) videoRef.current.srcObject = null;
            },
            { once: true },
          );
        }

        const mic = await navigator.mediaDevices.getUserMedia({
          audio: true,
          video: false,
        });

        setScreenStream(display);
        setMicStream(mic);

        await connectWebSocket();
        await ensureOutputAudio();
        await startMicStreaming(mic);
      } catch (e) {
        console.error(e);
        stopAllMedia();
        setLastError(e?.message || String(e));
      }
    })();
  };

  // 1 FPS screenshot stream to Gemini (vision).
  useEffect(() => {
    if (!isSharing) return;
    let alive = true;
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d", { willReadFrequently: false });

    const tick = async () => {
      if (!alive) return;
      try {
        const v = videoRef.current;
        if (!v || !ctx) return;
        const vw = v.videoWidth || 0;
        const vh = v.videoHeight || 0;
        if (vw < 2 || vh < 2) return;

        // Downscale to keep payload small.
        const maxW = 960;
        const scale = Math.min(1, maxW / vw);
        const w = Math.max(2, Math.round(vw * scale));
        const h = Math.max(2, Math.round(vh * scale));
        if (canvas.width !== w) canvas.width = w;
        if (canvas.height !== h) canvas.height = h;
        ctx.drawImage(v, 0, 0, w, h);

        const blob = await new Promise((resolve) =>
          canvas.toBlob(resolve, "image/jpeg", 0.65),
        );
        if (!blob) return;
        const b64 = await blobToB64(blob);
        sendImageB64("screen", b64, { ts: Date.now() });
      } catch {
        void 0;
      }
    };

    const id = window.setInterval(() => void tick(), 1000);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [isSharing, sendImageB64]);

  // Cleanup on unmount.
  useEffect(() => {
    return () => {
      teardownRealtime();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const isSpeaking = agentState === "speaking";
  const scale = 1 + Math.min(0.35, aiVolume * 0.35);
  const glow = Math.min(1, Math.max(0, aiVolume));

  const AVATARS = useMemo(
    () => [
      { id: "orb", name: "Orb", kind: "orb", a1: "45, 226, 230", a2: "124, 92, 255" },
      { id: "cube", name: "3D Cube", kind: "cube", a1: "124, 92, 255", a2: "45, 226, 230" },
      { id: "starfish", name: "Starfish", kind: "starfish", a1: "255, 189, 89", a2: "255, 107, 154" },
      { id: "building", name: "Building", kind: "building", a1: "45, 226, 230", a2: "46, 227, 122" },
      { id: "pyramid", name: "Pyramid", kind: "pyramid", a1: "255, 107, 154", a2: "124, 92, 255" },
    ],
    [],
  );

  const activeAvatar = useMemo(() => {
    const found = AVATARS.find((a) => a.id === avatarId);
    return found || AVATARS[0];
  }, [AVATARS, avatarId]);

  const avatarStyle = isSpeaking
    ? {
        transform: `scale(${scale})`,
        boxShadow: `0 0 ${18 + glow * 46}px rgba(${activeAvatar.a1}, ${0.12 + glow * 0.32}), 0 0 ${
          24 + glow * 56
        }px rgba(${activeAvatar.a2}, ${0.10 + glow * 0.26})`,
      }
    : undefined;

  const agentPanel = (
    <div className="agentCard">
      <div className="agentHeader">
        <div className="agentTitle">OmniLoop Agent</div>
        <div className={`agentBadge ${agentState}`}>{agentState}</div>
      </div>

      <div className="agentBody">
        <div className="agentOrbWrap">
          <div className="avatarShowcase" aria-label="Selected interviewer avatar">
            <div
              className={`avatar3d avatar-${activeAvatar.kind} ${isSpeaking ? "speaking" : "breathe"}`}
              style={{
                ...avatarStyle,
                ["--a1"]: activeAvatar.a1,
                ["--a2"]: activeAvatar.a2,
              }}
            >
              <div className="avatarInner" aria-hidden="true" />
              <span className="avatarQ" aria-hidden="true">
                O
              </span>
              <div className="avatarFx" aria-hidden="true" />
            </div>
          </div>
          <div className="orbMeta">
            <div className="orbName">Interviewer</div>
            <div className="orbState">
              {agentState === "speaking"
                ? "Speaking"
                : agentState === "listening"
                  ? "Listening"
                  : "Idle"}
            </div>
          </div>
        </div>

        <button className="primaryButton agentPrimary" onClick={startInterview} disabled={isSharing}>
          Start Interview
        </button>

        <button
          className="iconButton"
          type="button"
          onClick={endInterview}
          disabled={finalizing || !sessionId}
          style={{ width: "100%", marginTop: 8 }}
        >
          {finalizing ? "Finalizing…" : "End interview & email report"}
        </button>

        {finalReport?.report_uri ? (
          <div className="groundingPanel" style={{ marginTop: 10 }}>
            <div className="groundingTitle">Report</div>
            <div className="groundingSnip">
              Saved: <span className="mono">{String(finalReport.report_uri)}</span>
            </div>
            <div className="groundingSnip">
              Emailed: <span className="mono">{finalReport.emailed ? "yes" : "no"}</span> →{" "}
              <span className="mono">{String(finalReport.admin_email || "")}</span>
            </div>
            {!finalReport.emailed && finalReport.email_error ? (
              <div className="groundingSnip" style={{ color: "rgba(255,120,120,0.95)" }}>
                Email error: <span className="mono">{String(finalReport.email_error)}</span>
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="chatRow">
          <input
            className="chatInput"
            placeholder='Type "hello"…'
            value={chatInput}
            onChange={(e) => setChatInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && sendChat()}
          />
          <button className="chatSend" onClick={sendChat}>
            Send
          </button>
        </div>

        <div className="eventLog">
          {events.length === 0 ? (
            <div className="eventEmpty">No WebSocket traffic yet.</div>
          ) : (
            events.map((ev) => (
              <div key={ev.ts} className={`eventLine ${ev.dir}`}>
                <span className="eventDir">{ev.dir === "in" ? "←" : "→"}</span>
                <span className="eventText">
                  {typeof ev.data === "string" ? ev.data : JSON.stringify(ev.data)}
                </span>
              </div>
            ))
          )}
        </div>

        {grounding.length ? (
          <div className="groundingPanel">
            <div className="groundingTitle">Grounding</div>
            <div className="groundingList">
              {grounding.map((g) => (
                <div key={g.ts} className="groundingItem">
                  <div className={`groundingBadge ${g.source}`}>
                    {g.source === "resume" ? "Resume" : "Job"}
                  </div>
                  <div className="groundingBody">
                    <div className="groundingQuery">{g.query}</div>
                    <div className="groundingSnips">
                      {(g.snippets || []).slice(0, 2).map((s, i) => (
                        <div key={i} className="groundingSnip">
                          {s}
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        ) : null}

        {lastError ? (
          <div className="errorBox agentErrorBox">
            <div className="errorTitle">Error</div>
            <div className="errorBody">{lastError}</div>
          </div>
        ) : null}

        {decision ? (
          <div className="decisionPanel">
            <div className="decisionTitle">Decision</div>
            <div className="decisionRow">
              <div className={`decisionBadge ${decision.decision}`}>{decision.decision}</div>
              <div className="decisionMeta">
                <div className="decisionScore">
                  Overall: <span className="mono">{String(decision.overall ?? "—")}</span> / 4 •
                  Answers: <span className="mono">{String(decision.n ?? 0)}</span>
                </div>
                {Array.isArray(decision.gates) && decision.gates.length ? (
                  <div className="decisionGates">
                    Gates: <span className="mono">{decision.gates.join(", ")}</span>
                  </div>
                ) : (
                  <div className="decisionGates ok">No gates triggered</div>
                )}
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );

  const screenStage = (
    <div className="screenStage">
      <div className="screenFrame">
        <video ref={videoRef} className="screenStageVideo" autoPlay playsInline muted />

        {!isSharing ? (
          <div className="screenStageOverlay">
            <div className="screenStageOverlayInner">
              <div className="pipTitle">Screen share</div>
              <div className="pipSubtitle">
                Click <strong>Start Interview</strong>, then pick a{" "}
                <strong>different window</strong> or <strong>Entire Screen</strong>.
                Sharing this same window will create an “infinite mirror” effect (expected).
              </div>
            </div>
          </div>
        ) : (
          <div className="screenStageCornerHint">
            Tip: If you see an infinite mirror, you’re sharing this same window. Select a different
            window/entire screen.
          </div>
        )}
      </div>
    </div>
  );

  return (
    <div className="omniRoot splitRoot">
      <header className="topBar">
        <div className="brand">
          <div className="brandMark" aria-hidden="true">
            <span className="brandQ">O</span>
          </div>
          <div className="brandText">
            <div className="brandTitle">OmniLoop</div>
            <div className="brandSubtitle">Interview</div>
          </div>
        </div>
        <div className="topBarRight">
          <div className="statusPill" role="status" aria-live="polite">
            {statusText}
          </div>

          <div className="settingsWrap">
            <button
              id="omniloop-settings-btn"
              className="iconButton"
              type="button"
              aria-haspopup="menu"
              aria-expanded={isSettingsOpen ? "true" : "false"}
              aria-controls="omniloop-settings-menu"
              title="Settings"
              onClick={() => setIsSettingsOpen((v) => !v)}
            >
              <span className="iconGlyph" aria-hidden="true">
                ⚙︎
              </span>
              <span className="iconLabel">Settings</span>
            </button>

            {isSettingsOpen ? (
              <div id="omniloop-settings-menu" className="settingsMenu" role="menu">
                <div className="settingsTitle">Settings</div>
                <div className="settingsRow" role="menuitem">
                  <div className="settingsLeft">
                    <div className="settingsKey">Theme</div>
                    <div className="settingsHint">Light or Dark UI</div>
                  </div>
                  <div className="segmented" role="group" aria-label="Theme">
                    <button
                      type="button"
                      className={`segBtn ${theme === "light" ? "active" : ""}`}
                      onClick={() => setTheme("light")}
                    >
                      Light
                    </button>
                    <button
                      type="button"
                      className={`segBtn ${theme === "dark" ? "active" : ""}`}
                      onClick={() => setTheme("dark")}
                    >
                      Dark
                    </button>
                  </div>
                </div>

                <div className="settingsRow" role="menuitem">
                  <div className="settingsLeft">
                    <div className="settingsKey">Avatar</div>
                    <div className="settingsHint">Pick your interviewer</div>
                  </div>
                  <div className="settingsValue">{activeAvatar.name}</div>
                </div>

                <div className="settingsRow" role="menuitem">
                  <div className="settingsLeft">
                    <div className="settingsKey">Report email</div>
                    <div className="settingsHint">Where to send the PDF</div>
                  </div>
                  <input
                    className="settingsInput"
                    value={adminEmail}
                    onChange={(e) => setAdminEmail(e.target.value)}
                    placeholder="name@domain.com"
                    inputMode="email"
                    autoComplete="email"
                    spellCheck={false}
                  />
                </div>

                <div className="settingsRow" role="menuitem">
                  <div className="settingsLeft">
                    <div className="settingsKey">Architecture board</div>
                    <div className="settingsHint">Open a clean system-design canvas</div>
                  </div>
                  <button
                    type="button"
                    className="iconButton"
                    onClick={() => {
                      setBoardPrompt("Draw the high-level architecture, boundaries (VPC/regions), and request/data flows.");
                      setBoardOrigin("manual");
                      setBoardOpen(true);
                      setIsSettingsOpen(false);
                    }}
                  >
                    Open
                  </button>
                </div>

                <div className="settingsAvatarList" role="group" aria-label="Avatar selection">
                  {AVATARS.map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      className={`avatarOption ${a.id === avatarId ? "active" : ""}`}
                      onClick={() => setAvatarId(a.id)}
                    >
                      <span
                        className={`avatarMini avatar-${a.kind}`}
                        style={{ ["--a1"]: a.a1, ["--a2"]: a.a2 }}
                        aria-hidden="true"
                      />
                      <span className="avatarOptionName">{a.name}</span>
                      <span className="avatarOptionMark" aria-hidden="true">
                        {a.id === avatarId ? "✓" : ""}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      </header>

      <div className="splitBody">
        <section className="leftStage">
          <div className="leftFrame">
            <div className="leftHeader">
              <div className="leftTitle">Interviewer</div>
              <div className={`agentBadge ${agentState}`}>{agentState}</div>
            </div>

            <div className="leftContent">{agentPanel}</div>
          </div>
        </section>

        <section className="rightStage rightStageRel">
          {screenStage}
          <Suspense fallback={null}>
            <ArchitectureBoard
              open={boardOpen}
              theme={theme}
              sessionId={sessionId}
              prompt={boardPrompt}
              onClose={() => setBoardOpen(false)}
              onSendBoardUpdate={(p) => sendBoardUpdate(p)}
            onSendImage={(b64) => sendImageB64("board", b64)}
            />
          </Suspense>
          <CodingPanel
            open={codingOpen}
            config={codingConfig}
            onClose={() => setCodingOpen(false)}
            onSend={(language, code, tests) => sendCode(language, code, tests)}
            onSendImage={(b64) => sendImageB64("code", b64)}
          />
        </section>
      </div>
    </div>
  );
}

async function blobToB64(blob) {
  const ab = await blob.arrayBuffer();
  const bytes = new Uint8Array(ab);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

