import { useEffect, useRef, useState } from "react";
import Editor from "@monaco-editor/react";

let pyodidePromise = null;

async function loadPyodideOnce() {
  if (pyodidePromise) return pyodidePromise;
  pyodidePromise = (async () => {
    if (window.loadPyodide) {
      return await window.loadPyodide({ indexURL: "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/" });
    }

    await new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/pyodide.js";
      script.async = true;
      script.onload = resolve;
      script.onerror = reject;
      document.head.appendChild(script);
    });

    if (!window.loadPyodide) {
      throw new Error("Pyodide failed to load.");
    }
    return await window.loadPyodide({ indexURL: "https://cdn.jsdelivr.net/pyodide/v0.26.4/full/" });
  })();
  return pyodidePromise;
}

function toB64(s) {
  const bytes = new TextEncoder().encode(s);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

function buildRunner(code, tests) {
  const codeB64 = toB64(code || "");
  const testsB64 = toB64(tests || "");
  return `
import base64, json, sys, io, traceback

def _b64(s):
    if not s:
        return ""
    return base64.b64decode(s.encode("ascii")).decode("utf-8", errors="replace")

user_code = _b64("${codeB64}")
tests_raw = _b64("${testsB64}")

_stdout = io.StringIO()
_stderr = io.StringIO()
_old_out, _old_err = sys.stdout, sys.stderr
sys.stdout, sys.stderr = _stdout, _stderr

_exc = None
_test_results = None

try:
    ns = {}
    exec(user_code, ns, ns)

    # If tests is a JSON string of the form:
    # {"kind":"function","fn_name":"two_sum","cases":[{"args":[...],"expected":...,"name":"case1"}]}
    if tests_raw and tests_raw.lstrip().startswith("{"):
        spec = json.loads(tests_raw)
        if spec.get("kind") == "function":
            fn_name = spec.get("fn_name") or ""
            fn = ns.get(fn_name)
            if not callable(fn):
                raise Exception(f"Function '{fn_name}' not found.")
            results = []
            for idx, c in enumerate(spec.get("cases") or []):
                name = c.get("name") or f"case_{idx+1}"
                args = c.get("args") or []
                expected = c.get("expected")
                try:
                    got = fn(*args)
                    passed = got == expected
                    results.append({"name": name, "passed": passed, "got": got, "expected": expected})
                except Exception as e:
                    results.append({"name": name, "passed": False, "error": traceback.format_exc()})
            _test_results = results
    elif tests_raw:
        # Raw python tests: assertions or optionally define run_tests() returning list of dicts.
        exec(tests_raw, ns, ns)
        if callable(ns.get("run_tests")):
            _test_results = ns["run_tests"]()
except Exception:
    _exc = traceback.format_exc()
finally:
    sys.stdout, sys.stderr = _old_out, _old_err

result = {"stdout": _stdout.getvalue(), "stderr": _stderr.getvalue(), "error": _exc, "tests": _test_results}
`;
}

export default function CodingPanel({ open, config, onClose, onSend, onSendImage }) {
  const [code, setCode] = useState("");
  const [output, setOutput] = useState("");
  const [testResults, setTestResults] = useState(null);
  const [running, setRunning] = useState(false);
  const [pyReady, setPyReady] = useState(false);
  const pyRef = useRef(null);

  const prompt = config?.prompt || "";
  const starter = config?.starter_code || "";
  const tests = config?.tests || "";
  const language = config?.language || "python";
  const timeLimitMs = Number(config?.time_limit_ms || 0);

  useEffect(() => {
    if (!open) return;
    setOutput("");
    setTestResults(null);
    setCode(starter || defaultStarter(prompt));
  }, [open, starter, prompt]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    (async () => {
      try {
        const py = await loadPyodideOnce();
        if (!alive) return;
        pyRef.current = py;
        setPyReady(true);
      } catch (e) {
        setOutput(`Pyodide load failed: ${e?.message || String(e)}`);
      }
    })();
    return () => {
      alive = false;
    };
  }, [open]);

  const canRun = open && language === "python" && pyReady && !running;

  const run = async () => {
    if (!pyRef.current) return;
    setRunning(true);
    setOutput("");
    setTestResults(null);
    const runner = buildRunner(code, tests);
    try {
      const execPromise = pyRef.current.runPythonAsync(runner);
      if (timeLimitMs) {
        await Promise.race([
          execPromise,
          new Promise((_, reject) =>
            setTimeout(() => reject(new Error("Time limit exceeded (soft timeout).")), timeLimitMs),
          ),
        ]);
      } else {
        await execPromise;
      }

      const result = pyRef.current.globals.get("result")?.toJs?.() || {};
      const out = [];
      if (result.stdout) out.push(result.stdout);
      if (result.stderr) out.push(result.stderr);
      if (result.error) out.push(result.error);
      setOutput(out.join("\n").trim() || "(no output)");
      if (result.tests) {
        setTestResults(result.tests);
      }
    } catch (e) {
      setOutput(e?.message || String(e));
    } finally {
      setRunning(false);
    }
  };

  const sendToInterviewer = () => {
    if (!onSend) return;
    onSend("python", code, Array.isArray(testResults) ? testResults : []);
    try {
      const b64 = renderCodeJpegB64({
        title: "Candidate code (python)",
        code,
        maxLines: 44,
      });
      if (b64 && onSendImage) onSendImage(b64);
    } catch {
      // ignore
    }
  };

  if (!open) return null;

  return (
    <div className="codingOverlay" role="dialog" aria-label="Coding IDE">
      <div className="codingShell">
        <div className="codingTop">
          <div className="codingTitle">Coding (Python)</div>
          <div className="codingActions">
            <button className="iconButton" type="button" onClick={sendToInterviewer}>
              Send to interviewer
            </button>
            <button className="iconButton" type="button" onClick={onClose}>
              Close
            </button>
          </div>
        </div>

        <div className="codingBody">
          <div className="codingPrompt">
            <div className="codingPromptTitle">Problem</div>
            <div className="codingPromptText">{prompt || "—"}</div>
          </div>

          <div className="codingEditor">
            <Editor
              height="100%"
              defaultLanguage="python"
              value={code}
              onChange={(v) => setCode(v ?? "")}
              theme="vs-dark"
              options={{
                minimap: { enabled: false },
                fontSize: 13,
                wordWrap: "on",
                scrollBeyondLastLine: false,
              }}
            />
          </div>

          <div className="codingBottom">
            <button className="primaryButton" type="button" onClick={run} disabled={!canRun}>
              {running ? "Running…" : pyReady ? "Run" : "Loading Python…"}
            </button>
            <div className="codingOut">
              <div className="codingOutTitle">Output</div>
              <pre className="codingOutPre">{output}</pre>
            </div>
          </div>

          {Array.isArray(testResults) ? (
            <div className="testsPanel">
              <div className="testsTitle">Tests</div>
              <div className="testsList">
                {testResults.map((t, i) => {
                  const passed = Boolean(t.passed);
                  return (
                    <div key={i} className={`testRow ${passed ? "pass" : "fail"}`}>
                      <div className="testBadge">{passed ? "PASS" : "FAIL"}</div>
                      <div className="testName">{t.name || `case_${i + 1}`}</div>
                      {!passed ? (
                        <div className="testDetail">
                          {t.error
                            ? String(t.error)
                            : `expected=${JSON.stringify(t.expected)} got=${JSON.stringify(t.got)}`}
                        </div>
                      ) : null}
                    </div>
                  );
                })}
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function defaultStarter() {
  return `def solve():\n    # TODO: implement\n    pass\n\n\nif __name__ == "__main__":\n    solve()\n`;
}

function renderCodeJpegB64({ title, code, maxLines = 40 }) {
  const lines = String(code || "").replace(/\r\n/g, "\n").split("\n").slice(0, maxLines);
  const font = '13px ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", "Courier New", monospace';
  const lineH = 18;
  const pad = 18;
  const gutter = 44;
  const w = 980;
  const h = Math.max(180, pad * 2 + 34 + lines.length * lineH + 10);

  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return "";

  // Background
  ctx.fillStyle = "#0b0c10";
  ctx.fillRect(0, 0, w, h);

  // Header
  ctx.fillStyle = "rgba(255,255,255,0.92)";
  ctx.font = "700 14px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
  ctx.fillText(title || "Code", pad, pad + 16);

  // Frame
  const top = pad + 26;
  ctx.strokeStyle = "rgba(255,255,255,0.10)";
  ctx.lineWidth = 1;
  roundRect(ctx, pad, top, w - pad * 2, h - top - pad, 12);
  ctx.stroke();

  // Gutter
  ctx.fillStyle = "rgba(255,255,255,0.04)";
  ctx.fillRect(pad + 1, top + 1, gutter, h - top - pad - 2);
  ctx.strokeStyle = "rgba(255,255,255,0.08)";
  ctx.beginPath();
  ctx.moveTo(pad + gutter + 1, top + 1);
  ctx.lineTo(pad + gutter + 1, h - pad - 1);
  ctx.stroke();

  // Text
  ctx.font = font;
  let y = top + 26;
  for (let i = 0; i < lines.length; i++) {
    const ln = String(i + 1);
    ctx.fillStyle = "rgba(255,255,255,0.38)";
    ctx.fillText(ln, pad + gutter - 10 - ctx.measureText(ln).width, y);
    ctx.fillStyle = "rgba(255,255,255,0.90)";
    ctx.fillText(lines[i], pad + gutter + 14, y);
    y += lineH;
  }

  const url = canvas.toDataURL("image/jpeg", 0.78);
  const idx = url.indexOf("base64,");
  return idx >= 0 ? url.slice(idx + 7) : "";
}

function roundRect(ctx, x, y, w, h, r) {
  const rr = Math.max(0, Math.min(r, Math.min(w, h) / 2));
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

