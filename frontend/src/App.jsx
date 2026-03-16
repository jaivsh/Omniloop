import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import "./App.css";
import Landing from "./pages/Landing.jsx";
import LearnMore from "./pages/LearnMore.jsx";
import Setup from "./pages/Setup.jsx";
import Interview from "./pages/Interview.jsx";

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/learn" element={<LearnMore />} />
        <Route path="/setup" element={<Setup />} />
        <Route path="/interview" element={<Interview />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </BrowserRouter>
  );
}
