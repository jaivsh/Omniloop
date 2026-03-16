import { Link } from "react-router-dom";

export default function LearnMore() {
  return (
    <div className="setupRoot">
      <header className="landingTop">
        <div className="brand">
          <div className="brandMark" aria-hidden="true">
            <span className="brandQ">O</span>
          </div>
          <div className="brandText">
            <div className="brandTitle">OmniLoop</div>
            <div className="brandSubtitle">Learn more</div>
          </div>
        </div>

        <div style={{ display: "flex", gap: 10 }}>
          <Link className="iconButton" to="/setup">
            Start interview
          </Link>
          <Link className="iconButton" to="/">
            Home
          </Link>
        </div>
      </header>

      <main className="setupMain">
        <div className="setupGrid">
          <section className="setupCard">
            <div className="setupTitle">What OmniLoop is</div>
            <div className="setupHint">
              OmniLoop is a real-time, bi-directional streaming AI interviewer built to simulate
              high-signal technical interviews (voice-first, project-aware, and strict-by-default).
            </div>

            <div className="setupPreview" style={{ marginTop: 14 }}>
              <div className="setupPreviewTitle">Core capabilities</div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">Real-time voice</div>
                <div className="setupPreviewVal">
                  Speak naturally. The interviewer listens and responds with low-latency audio.
                </div>
              </div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">Screen-aware</div>
                <div className="setupPreviewVal">
                  Stream screenshots during the interview so the interviewer can ask project-specific
                  questions based on what’s on your screen.
                </div>
              </div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">Resume-aware</div>
                <div className="setupPreviewVal">
                  Optional resume + job description context enables grounded follow-ups (with explicit
                  citations when tools are used).
                </div>
              </div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">In-browser IDE</div>
                <div className="setupPreviewVal">
                  When a coding question comes up, an in-browser Python IDE opens so you can solve and
                  run code with tests, then send your solution back to the interviewer.
                </div>
              </div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">Architecture board</div>
                <div className="setupPreviewVal">
                  For system design questions, a whiteboard-style canvas can open on demand for boxes,
                  arrows, and flows.
                </div>
              </div>
            </div>
          </section>

          <section className="setupCard">
            <div className="setupTitle">Privacy & session model</div>
            <div className="setupHint">
              OmniLoop is designed to keep your resume/context <strong>session-only</strong>. If the
              backend restarts, in-memory sessions reset and you’ll create a new session in Setup.
            </div>

            <div className="setupPreview" style={{ marginTop: 14 }}>
              <div className="setupPreviewTitle">What gets stored</div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">During a session</div>
                <div className="setupPreviewVal">
                  Resume text, job description, transcript events, and artifacts (like report PDFs),
                  depending on your deployment configuration.
                </div>
              </div>
              <div className="setupPreviewRow">
                <div className="setupPreviewKey">After you end</div>
                <div className="setupPreviewVal">
                  A PDF report can be generated and emailed to an admin address if SMTP is configured.
                </div>
              </div>
            </div>

            <div className="setupActions" style={{ marginTop: 14 }}>
              <Link className="primaryButton" to="/setup">
                Go to Setup
              </Link>
              <Link className="iconButton" to="/interview">
                Open Interview (needs session_id)
              </Link>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}

