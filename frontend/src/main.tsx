import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { takeLink } from "./views/merle/panel";
import "./design/tokens.css";

takeLink();
createRoot(document.getElementById("root")!).render(<App />);
