import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// 디자인 시스템(핸드오프 복사본) → 앱 글루 순서. 뒤집히면 덮어쓰기가 뒤집힌다.
import "./styles/ds-system.css";
import "./styles/app.css";
import App from "./App.jsx";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
