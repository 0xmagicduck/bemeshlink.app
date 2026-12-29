import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { offerTools } from "./app/webmcp";
import { takeLink } from "./views/merle/panel";
import "./design/tokens.css";

takeLink();
createRoot(document.getElementById("root")!).render(<App />);
void offerTools();
