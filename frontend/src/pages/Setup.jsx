import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";

const API_BASE = "http://localhost:8000";

export default function Setup() {
  const nav = useNavigate();
  const fileRef = useRef(null);

  const [creating, setCreating] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [sessionId, setSessionId] = useState("");
  const [lastError, setLastError] = useState("");
  const [preview, setPreview] = useState(null);

  const [role, setRole] = useState("Software Engineer");
  const [level, setLevel] = useState("L6");
  const [focus, setFocus] = useState("System Design + Coding");
  const [company, setCompany] = useState("");
  const [contextText, setContextText] = useState("");
  const [jobDescription, setJobDescription] = useState("");

  useEffect(() => {
    // Recover any in-progress session (optional convenience).
    try {
      const sid = window.localStorage.getItem("omniloop_session_id") || "";
      if (sid) setSessionId(sid);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    try {
      if (sessionId) window.localStorage.setItem("omniloop_session_id", sessionId);
    } catch {
      // ignore
    }
  }, [sessionId]);

  const canContinue = useMemo(() => {
    const hasFile = Boolean(fileRef.current?.files?.[0]);
    const hasContext = Boolean(contextText.trim());
    const hasJob = Boolean(jobDescription.trim());
    return Boolean(sessionId) && (hasFile || hasContext || hasJob) && !uploading;
  }, [contextText, jobDescription, sessionId, uploading]);

  const createSession = async () => {
    if (creating) return;
    setLastError("");
    setCreating(true);
    try {
      const res = await fetch(`${API_BASE}/api/session`, { method: "POST" });
      if (!res.ok) throw new Error(`Create session failed (${res.status})`);
      const data = await res.json();
      const sid = data.session_id;
      setSessionId(sid);
      setPreview(null);
      return sid;
    } catch (e) {
      setLastError(e?.message || String(e));
    } finally {
      setCreating(false);
    }
    return "";
  };

  const resetSession = () => {
    try {
      window.localStorage.removeItem("omniloop_session_id");
    } catch {
      // ignore
    }
    setSessionId("");
    setPreview(null);
  };

  const uploadProfile = async () => {
    const attemptUpload = async (sid) => {
      const fd = new FormData();
      const file = fileRef.current?.files?.[0] || null;
      if (file) fd.append("resume_file", file);
      if (contextText.trim()) fd.append("context_text", contextText.trim());
      if (jobDescription.trim()) fd.append("job_description", jobDescription.trim());
      fd.append("role", role);
      fd.append("level", level);
      fd.append("focus", focus);
      if (company.trim()) fd.append("company", company.trim());

      const res = await fetch(`${API_BASE}/api/session/${sid}/profile`, {
        method: "POST",
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      return { res, data };
    };

    let sid = sessionId || (await createSession());
    if (!sid) return;

    setLastError("");
    setUploading(true);
    try {
      let { res, data } = await attemptUpload(sid);

      // Common local-dev case: backend restarted, session store is empty -> 404.
      if (!res.ok && res.status === 404) {
        resetSession();
        sid = await createSession();
        if (!sid) throw new Error("Session expired. Could not create a new session.");
        ({ res, data } = await attemptUpload(sid));
      }

      if (!res.ok) throw new Error(data?.detail || `Upload failed (${res.status})`);
      setPreview(data.profile_preview || null);
    } catch (e) {
      setLastError(e?.message || String(e));
    } finally {
      setUploading(false);
    }
  };

  const startInterview = async () => {
    // Ensure profile upload ran at least once (so the session has context).
    if (!preview) await uploadProfile();
    const sid = sessionId || window.localStorage.getItem("omniloop_session_id") || "";
    if (!sid) return;
    nav(`/interview?session_id=${encodeURIComponent(sid)}`);
  };

  return (
    <div className="setupRoot">
      <header className="landingTop">
        <div className="brand">
          <div className="brandMark" aria-hidden="true">
            <span className="brandQ">Q</span>
          </div>
          <div className="brandText">
            <div className="brandTitle">OmniLoop</div>
            <div className="brandSubtitle">Setup</div>
          </div>
        </div>

        <button className="iconButton" type="button" onClick={createSession} disabled={creating}>
          {sessionId ? "New session" : creating ? "Creating…" : "Create session"}
        </button>
      </header>

      <main className="setupMain">
        <div className="setupGrid">
          <section className="setupCard">
            <div className="setupTitle">Interview settings</div>
            <div className="setupRow">
              <label className="setupLabel">Role</label>
              <input className="setupInput" value={role} onChange={(e) => setRole(e.target.value)} />
            </div>
            <div className="setupRow">
              <label className="setupLabel">Level</label>
              <input className="setupInput" value={level} onChange={(e) => setLevel(e.target.value)} />
            </div>
            <div className="setupRow">
              <label className="setupLabel">Focus</label>
              <input className="setupInput" value={focus} onChange={(e) => setFocus(e.target.value)} />
            </div>
            <div className="setupRow">
              <label className="setupLabel">Company (optional)</label>
              <input
                className="setupInput"
                value={company}
                onChange={(e) => setCompany(e.target.value)}
                placeholder="e.g. Google"
              />
            </div>
          </section>

          <section className="setupCard">
            <div className="setupTitle">Resume + job context</div>
            <div className="setupHint">
              Your resume/job-context is stored only for this session and expires automatically.
            </div>

            <div className="setupRow">
              <label className="setupLabel">Resume (PDF recommended)</label>
              <input ref={fileRef} className="setupFile" type="file" accept=".pdf,.docx" />
            </div>

            <div className="setupRow">
              <label className="setupLabel">Job description (recommended)</label>
              <textarea
                className="setupTextarea"
                value={jobDescription}
                onChange={(e) => setJobDescription(e.target.value)}
                placeholder="Paste the JD, responsibilities, must-haves, stack, and success criteria…"
              />
            </div>

            <div className="setupRow">
              <label className="setupLabel">Anything else we should know?</label>
              <textarea
                className="setupTextarea"
                value={contextText}
                onChange={(e) => setContextText(e.target.value)}
                placeholder="Target role, strengths, weak areas, past projects you want to highlight…"
              />
            </div>

            <div className="setupActions">
              <button className="iconButton" type="button" onClick={uploadProfile} disabled={uploading}>
                {uploading ? "Processing…" : preview ? "Re-process" : "Process resume"}
              </button>
              <button className="primaryButton" type="button" onClick={startInterview} disabled={!canContinue}>
                Start Interview
              </button>
            </div>

            {preview ? (
              <div className="setupPreview">
                <div className="setupPreviewTitle">Preview</div>
                <div className="setupPreviewRow">
                  <div className="setupPreviewKey">Summary</div>
                  <div className="setupPreviewVal">{preview.candidate_summary || "—"}</div>
                </div>
                <div className="setupPreviewRow">
                  <div className="setupPreviewKey">Skills</div>
                  <div className="setupPreviewVal">
                    {(preview.skills || []).length ? preview.skills.join(", ") : "—"}
                  </div>
                </div>
                {preview.profile_build_ok === false ? (
                  <div className="setupPreviewRow">
                    <div className="setupPreviewKey">Note</div>
                    <div className="setupPreviewVal">
                      Profile build ran in fallback mode
                      {preview.profile_build_error ? ` (${preview.profile_build_error})` : ""}.
                    </div>
                  </div>
                ) : null}
              </div>
            ) : null}

            {lastError ? (
              <div className="errorBox">
                <div className="errorTitle">Error</div>
                <div className="errorBody">{lastError}</div>
              </div>
            ) : null}

            <div className="setupFoot">
              Session ID: <span className="mono">{sessionId || "—"}</span>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}

