import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import "./theme.css";

// Results viewer. The legacy serving demo (src/legacy/ServingDemo.jsx) is intentionally not rendered.
createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
