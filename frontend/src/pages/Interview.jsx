import { useMemo } from "react";
import { useSearchParams } from "react-router-dom";
import InterviewApp from "../interview/InterviewApp.jsx";

export default function Interview() {
  const [sp] = useSearchParams();
  const sessionId = sp.get("session_id") || "";
  const sid = useMemo(() => sessionId.trim(), [sessionId]);
  return <InterviewApp sessionId={sid} />;
}

