import "@excalidraw/excalidraw/index.css";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Excalidraw, exportToBlob } from "@excalidraw/excalidraw";

function safeJsonSize(obj) {
  try {
    return new Blob([JSON.stringify(obj)]).size;
  } catch {
    return Infinity;
  }
}

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

function summarizeScene(elements) {
  const els = Array.isArray(elements) ? elements.filter((e) => e && !e.isDeleted) : [];
  const byId = new Map();
  for (const e of els) byId.set(e.id, e);

  const textByContainer = new Map();
  for (const e of els) {
    if (e.type === "text" && e.containerId && (e.text || "").trim()) {
      const prev = textByContainer.get(e.containerId) || "";
      const next = (prev ? prev + " / " : "") + String(e.text).trim();
      textByContainer.set(e.containerId, next.slice(0, 120));
    }
  }

  const nodes = [];
  for (const e of els) {
    if (e.type === "rectangle" || e.type === "ellipse" || e.type === "diamond") {
      const label = textByContainer.get(e.id) || "";
      if (label) nodes.push(label);
    }
  }

  const groups = [];
  for (const e of els) {
    if (e.type === "frame" && (e.name || "").trim()) {
      groups.push(String(e.name).trim().slice(0, 80));
    }
  }

  const edges = [];
  for (const e of els) {
    if (e.type !== "arrow") continue;
    const fromId = e.startBinding?.elementId;
    const toId = e.endBinding?.elementId;
    const from = fromId ? textByContainer.get(fromId) : "";
    const to = toId ? textByContainer.get(toId) : "";
    const label = (e.text || "").trim();
    if (from && to) {
      edges.push(`${from} -> ${to}${label ? ` (${label.slice(0, 60)})` : ""}`);
    }
  }

  const uniq = (arr) => Array.from(new Set(arr.map((s) => s.trim()).filter(Boolean)));
  const n = uniq(nodes).slice(0, 25);
  const e = uniq(edges).slice(0, 30);
  const g = uniq(groups).slice(0, 12);

  const lines = [];
  lines.push(`NODES(${n.length}): ${n.join(", ") || "—"}`);
  if (e.length) lines.push(`FLOWS(${e.length}): ${e.join(" | ")}`);
  if (g.length) lines.push(`BOUNDARIES(${g.length}): ${g.join(", ")}`);
  return lines.join("\n");
}

export default function ArchitectureBoard({
  open,
  theme = "dark",
  sessionId = "",
  prompt = "",
  onClose,
  onSendBoardUpdate,
  onSendImage,
}) {
  const [api, setApi] = useState(null);
  const [status, setStatus] = useState("");
  const sceneRef = useRef({ elements: [], appState: null, files: null });
  const dirtyRef = useRef(false);

  const storageKey = useMemo(() => {
    const sid = (sessionId || "no_session").trim() || "no_session";
    return `omniloop_arch_board_${sid}`;
  }, [sessionId]);

  const initialData = useMemo(() => {
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return null;
      return parsed;
    } catch {
      return null;
    }
  }, [storageKey]);

  const sendUpdateInternal = useCallback((opts = {}) => {
    const { auto = false, silent = false } = opts;
    const { elements } = sceneRef.current || {};
    const summary = summarizeScene(elements);
    const scene = {
      elements: Array.isArray(elements) ? elements : [],
      appState: { theme, name: "Architecture Board" },
    };

    const size = safeJsonSize(scene);
    const payload = {
      type: "board_update",
      kind: "architecture",
      session_id: sessionId || "",
      summary,
      scene: size < 220_000 ? scene : null, // avoid huge WS frames
      auto,
    };

    const ok = onSendBoardUpdate?.(payload);
    if (!ok) {
      if (!silent) setStatus("Could not send (WebSocket not connected).");
      return false;
    }
    if (!silent) {
      setStatus(size < 220_000 ? "Sent board + summary to interviewer." : "Sent summary to interviewer (board too large).");
    }
    dirtyRef.current = false;
    return true;
  }, [onSendBoardUpdate, sessionId, theme]);

  // Flush a compact update on unmount (e.g., backend auto-close).
  useEffect(() => {
    return () => {
      try {
        if (dirtyRef.current) {
          sendUpdateInternal({ auto: true, silent: true });
        }
      } catch {
        // ignore
      }
    };
  }, [sendUpdateInternal]);

  // Persist board locally (throttled).
  useEffect(() => {
    if (!open || !api) return;
    let t = 0;
    const unsub = api.onChange((elements, appState, files) => {
      sceneRef.current = { elements, appState, files };
      dirtyRef.current = true;
      window.clearTimeout(t);
      t = window.setTimeout(() => {
        try {
          const payload = {
            elements,
            appState: {
              // keep this compact and stable across sessions
              theme: appState?.theme || theme,
              viewBackgroundColor: appState?.viewBackgroundColor,
              name: "Architecture Board",
            },
          };
          window.localStorage.setItem(storageKey, JSON.stringify(payload));
        } catch {
          // ignore
        }
      }, 450);
    });
    return () => {
      window.clearTimeout(t);
      unsub?.();
    };
  }, [open, api, storageKey, theme]);

  const sendUpdate = async () => {
    const ok = sendUpdateInternal({ auto: false, silent: false });
    if (!ok) return;
    // Also send a compact visual snapshot so Gemini can "see" the diagram.
    try {
      if (!api) return;
      const elements = api.getSceneElements();
      if (!elements || !elements.length) return;
      const appState = api.getAppState();
      const files = api.getFiles();

      const doExport = async (withMax) => {
        return await exportToBlob({
          elements,
          appState: {
            ...appState,
            exportWithDarkMode: theme === "dark",
            exportBackground: true,
          },
          files,
          mimeType: "image/jpeg",
          quality: 0.82,
          exportPadding: 18,
          ...(withMax ? { maxWidthOrHeight: 1280 } : null),
        });
      };

      let blob = null;
      try {
        blob = await doExport(true);
      } catch {
        blob = await doExport(false);
      }
      if (!blob) return;
      const b64 = await blobToB64(blob);
      onSendImage?.(b64);
    } catch {
      // ignore
    }
  };

  // Background autosend while user is actively drawing (keeps backend state fresh, no LLM spam).
  useEffect(() => {
    if (!open) return;
    const id = window.setInterval(() => {
      try {
        if (!dirtyRef.current) return;
        sendUpdateInternal({ auto: true, silent: true });
      } catch {
        // ignore
      }
    }, 12000);
    return () => window.clearInterval(id);
  }, [open, sendUpdateInternal]);

  const downloadPng = async () => {
    if (!api) return;
    const elements = api.getSceneElements();
    if (!elements || !elements.length) {
      setStatus("Nothing to export yet.");
      return;
    }
    try {
      const blob = await exportToBlob({
        elements,
        appState: { ...api.getAppState(), exportWithDarkMode: theme === "dark" },
        files: api.getFiles(),
        mimeType: "image/png",
        quality: 0.92,
        exportPadding: 18,
      });
      downloadBlob(blob, "omniloop-architecture.png");
      setStatus("Downloaded PNG.");
    } catch (e) {
      setStatus(e?.message || String(e));
    }
  };

  const copyJson = async () => {
    try {
      const { elements, appState } = sceneRef.current || {};
      const scene = {
        elements: Array.isArray(elements) ? elements : [],
        appState: {
          theme: appState?.theme || theme,
          name: "Architecture Board",
        },
      };
      await navigator.clipboard.writeText(JSON.stringify(scene, null, 2));
      setStatus("Copied board JSON to clipboard.");
    } catch {
      setStatus("Clipboard copy failed.");
    }
  };

  const tidyView = () => {
    if (!api) return;
    try {
      api.scrollToContent(undefined, { fitToContent: true, animate: true, duration: 450 });
      api.setToast?.({ message: "Tidied view (fit to content).", duration: 1200 });
    } catch {
      // ignore
    }
  };

  const close = () => {
    try {
      if (dirtyRef.current) sendUpdateInternal({ auto: false, silent: true });
    } catch {
      // ignore
    }
    onClose?.();
  };

  if (!open) return null;
  const hasStatus = Boolean(status);

  return (
    <div className="boardOverlay" role="dialog" aria-label="Architecture board">
      <div className="boardShell">
        <div className="boardTop">
          <div className="boardTitle">Architecture Board</div>
          <div className="boardPrompt">{prompt ? prompt : "Use boxes + arrows. Avoid freehand for a clean diagram."}</div>
          <div className="boardActions">
            <button className="iconButton" type="button" onClick={sendUpdate}>
              Send summary
            </button>
            <button className="iconButton" type="button" onClick={tidyView}>
              Clean up view
            </button>
            <button className="iconButton" type="button" onClick={copyJson}>
              Copy JSON
            </button>
            <button className="iconButton" type="button" onClick={downloadPng}>
              Download PNG
            </button>
            <button className="iconButton" type="button" onClick={close}>
              Close
            </button>
          </div>
        </div>

        <div className={`boardStatus ${hasStatus ? "" : "empty"}`} aria-live="polite">
          {hasStatus ? status : "\u00A0"}
        </div>

        <div className="boardCanvas">
          <Excalidraw
            theme={theme === "dark" ? "dark" : "light"}
            gridModeEnabled={true}
            UIOptions={{
              canvasActions: {
                loadScene: false,
                saveToActiveFile: false,
                export: { saveFileToDisk: true },
                toggleTheme: false,
              },
            }}
            excalidrawAPI={(a) => {
              setApi(a);
              try {
                a.setActiveTool({ type: "selection" });
              } catch {
                // ignore
              }
            }}
            initialData={
              initialData || {
                appState: {
                  name: "Architecture Board",
                  viewBackgroundColor: theme === "dark" ? "#0b0c10" : "#ffffff",
                },
                elements: [],
              }
            }
          />
        </div>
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

