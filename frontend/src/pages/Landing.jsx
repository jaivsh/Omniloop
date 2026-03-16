import { Link } from "react-router-dom";

export default function Landing() {
  return (
    <div className="landingRoot">
      <header className="landingTop">
        <div className="brand">
          <div className="brandMark" aria-hidden="true">
            <span className="brandQ">O</span>
          </div>
          <div className="brandText">
            <div className="brandTitle">OmniLoop</div>
            <div className="brandSubtitle">Real-time interview simulator</div>
          </div>
        </div>

        <Link className="iconButton" to="/setup">
          Start interview
        </Link>
      </header>

      <main className="landingMain">
        <div className="landingHero">
          <div className="landingHeadline">Practice like it’s the real loop.</div>
          <div className="landingSub">
            Voice-first, real-time interviewer. Bring your resume, set your target role, and
            get a structured technical interview.
          </div>

          <div className="landingBullets">
            <div className="landingBullet">
              <div className="landingBulletTitle">Bi-directional voice</div>
              <div className="landingBulletBody">
                Speak naturally. The interviewer listens and responds in real time.
              </div>
            </div>
            <div className="landingBullet">
              <div className="landingBulletTitle">Resume-aware</div>
              <div className="landingBulletBody">
                Optional resume upload helps tailor questions and follow-ups.
              </div>
            </div>
            <div className="landingBullet">
              <div className="landingBulletTitle">Session-only privacy</div>
              <div className="landingBulletBody">
                Your resume/context is stored only for this session and expires automatically.
              </div>
            </div>
          </div>

          <div className="landingCtas">
            <Link className="primaryButton" to="/setup">
              Start interview
            </Link>
            <Link className="secondaryLink" to="/learn">
              Learn more
            </Link>
          </div>
        </div>

        <section id="how" className="landingHow">
          <div className="landingHowTitle">How it works</div>
          <div className="landingHowGrid">
            <div className="howCard">
              <div className="howNum">1</div>
              <div className="howText">Upload resume (optional) + add context.</div>
            </div>
            <div className="howCard">
              <div className="howNum">2</div>
              <div className="howText">Choose role/level/focus and confirm.</div>
            </div>
            <div className="howCard">
              <div className="howNum">3</div>
              <div className="howText">Start the live interview and share your screen.</div>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}

