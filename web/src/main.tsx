import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";

import { App } from "./App";
import "./styles.css";

const container = document.getElementById("root");
if (!container) {
  throw new Error("The page is missing its #root element.");
}

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
