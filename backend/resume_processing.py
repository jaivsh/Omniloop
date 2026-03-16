from __future__ import annotations

import io
import re
from typing import List, Optional, Tuple


def _clean_text(text: str) -> str:
    # Collapse whitespace but keep paragraphs somewhat intact.
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def parse_resume_bytes(filename: str, data: bytes) -> str:
    lower = (filename or "").lower()
    if lower.endswith(".pdf"):
        try:
            from pypdf import PdfReader  # type: ignore
        except Exception as e:
            raise RuntimeError("Missing PDF parser dependency (pypdf).") from e

        reader = PdfReader(io.BytesIO(data))
        parts: List[str] = []
        for page in reader.pages:
            try:
                t = page.extract_text() or ""
            except Exception:
                t = ""
            if t:
                parts.append(t)
        return _clean_text("\n\n".join(parts))

    if lower.endswith(".docx"):
        # Optional: only works if python-docx is installed.
        try:
            import docx  # type: ignore
        except Exception as e:
            raise RuntimeError(
                "DOCX upload is not enabled yet (install python-docx or upload PDF)."
            ) from e

        doc = docx.Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs if p.text and p.text.strip()]
        return _clean_text("\n".join(parts))

    raise RuntimeError("Unsupported file type. Please upload a PDF (or DOCX if enabled).")


def chunk_text(text: str, *, max_chars: int = 900, overlap: int = 120) -> List[str]:
    text = _clean_text(text)
    if not text:
        return []

    chunks: List[str] = []
    i = 0
    n = len(text)
    while i < n:
        end = min(n, i + max_chars)
        # Try to cut on paragraph boundary or sentence-ish boundary.
        cut = text.rfind("\n\n", i, end)
        if cut == -1:
            cut = text.rfind(". ", i, end)
        if cut == -1 or cut <= i + 200:
            cut = end
        chunk = text[i:cut].strip()
        if chunk:
            chunks.append(chunk)
        if cut >= n:
            break
        i = max(0, cut - overlap)
    return chunks


def keyword_search(chunks: List[str], query: str, *, k: int = 4) -> List[Tuple[int, float]]:
    # Simple fallback ranking when embeddings aren't available.
    q = re.findall(r"[a-z0-9]{2,}", (query or "").lower())
    if not q:
        return []
    qset = set(q)
    scored: List[Tuple[int, float]] = []
    for idx, ch in enumerate(chunks):
        words = re.findall(r"[a-z0-9]{2,}", ch.lower())
        if not words:
            continue
        wset = set(words)
        overlap = len(qset & wset)
        if overlap:
            scored.append((idx, float(overlap)))
    scored.sort(key=lambda t: t[1], reverse=True)
    return scored[:k]


_RE_EMAIL = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
_RE_URL = re.compile(r"https?://\S+", re.IGNORECASE)
# Very loose phone matcher; only used for preview redaction.
_RE_PHONE = re.compile(r"(\+?\d[\d\s().-]{7,}\d)")


def redact_pii(text: str) -> str:
    t = text or ""
    t = _RE_EMAIL.sub("[redacted-email]", t)
    t = _RE_URL.sub("[redacted-url]", t)
    t = _RE_PHONE.sub("[redacted-phone]", t)
    return t


def compact_summary(text: str, *, max_chars: int = 420) -> str:
    """
    Create a short, UI-safe summary snippet. This is only for previewing on the Setup page,
    not for embeddings/RAG.
    """
    t = redact_pii(_clean_text(text or ""))
    if not t:
        return ""

    # If the resume starts with a long contact/header line, try to skip it.
    # Prefer sections that read like an "about" (experience/projects) over education.
    low = t.lower()
    for key in ("summary", "experience", "projects", "skills", "education"):
        idx = low.find(key)
        if 0 <= idx <= 240:
            t = t[idx:]
            break

    # Prefer first couple of sentences if present.
    parts = re.split(r"(?<=[.!?])\s+", t)
    out = ""
    for p in parts:
        if not p:
            continue
        if len(out) + len(p) + 1 > max_chars:
            break
        out = (out + " " + p).strip()
        if len(out) >= max_chars * 0.70:
            break

    if not out:
        out = t[:max_chars]
    out = out.strip()
    if len(out) > max_chars:
        out = out[: max_chars - 1].rstrip() + "…"
    return out


def extract_skills(text: str, *, max_items: int = 18) -> List[str]:
    """
    Heuristic skills extraction used as a fallback when structured profile build fails.
    """
    t = _clean_text(text or "")
    if not t:
        return []

    low = t.lower()
    # Grab the text after the first "skills" heading/label if present.
    start = low.find("skills")
    window = ""
    if start != -1:
        window = t[start : start + 900]
        # Cut at likely next heading.
        cut = len(window)
        for h in ("education", "experience", "projects", "certifications", "achievements", "publications"):
            j = window.lower().find(h)
            if j != -1 and j > 10:
                cut = min(cut, j)
        window = window[:cut]
    else:
        # If there's no explicit skills section, use the whole text but keep it bounded.
        window = t[:1200]

    window = redact_pii(window)
    # Split on common separators.
    raw = re.split(r"[\n\r,|•·∙●\u2022]+", window)
    items: List[str] = []
    seen = set()

    def add(tok: str) -> None:
        s = tok.strip().strip("-–—:;").strip()
        if not s:
            return
        if len(s) < 2 or len(s) > 40:
            return
        # Avoid sentence fragments.
        if s.endswith(".") or s.endswith("•"):
            return
        words = [w for w in re.split(r"\s+", s) if w]
        if len(words) > 4:
            return
        sl = s.lower()
        # Drop very common non-skill words found in bullet fragments.
        if any(k in sl for k in ("achieving", "conducted", "deployed", "elevated", "facilitating", "resulting")):
            return
        sl = s.lower()
        if sl in ("skills", "skill", "technical skills"):
            return
        if sl in seen:
            return
        seen.add(sl)
        items.append(s)

    for r in raw:
        # Further split on " / " and " • " style separators.
        for tok in re.split(r"\s{2,}|\s*/\s*", r):
            add(tok)
        if len(items) >= max_items:
            break

    # Tiny inference fallback for common ML/SE stacks.
    if len(items) < 6:
        common = [
            "Python",
            "SQL",
            "Machine Learning",
            "Deep Learning",
            "PyTorch",
            "TensorFlow",
            "scikit-learn",
            "Docker",
            "Kubernetes",
            "GCP",
            "AWS",
            "Linux",
            "Git",
        ]
        for c in common:
            if c.lower() in low and c.lower() not in seen:
                items.append(c)
                seen.add(c.lower())
            if len(items) >= max_items:
                break

    return items[:max_items]

