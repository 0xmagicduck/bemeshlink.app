import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { takeLink } from "./views/merle/panel";
import "./design/tokens.css";

takeLink(location.pathname + location.search);      // the secret of a private link leaves the address before anything reads it
createRoot(document.getElementById("root")!).render(<App />);
