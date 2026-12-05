(() => {
  try {
    const theme = localStorage.getItem("mi-theme");
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  } catch {
    // The browser may disable its local storage.
  }

  const field = document.getElementById("mcp-url");
  const prompt = document.getElementById("mcp-prompt");
  const endpoint = new URL(field.value, document.baseURI);
  prompt.value = prompt.value.replace(field.value, endpoint.href);
  field.value = endpoint.href;

  const vscode = document.getElementById("install-vscode");
  const cursor = document.getElementById("install-cursor");
  const claude = document.getElementById("install-claude");
  const config = { url: endpoint.href };
  vscode.href = "vscode:mcp/install?" + encodeURIComponent(JSON.stringify({
    name: "brumesh-insight", type: "http", ...config,
  }));
  cursor.href = "https://cursor.com/install-mcp?" + new URLSearchParams({
    name: "brumesh-insight", config: btoa(JSON.stringify(config)),
  });
  if (endpoint.protocol === "https:" && !endpoint.port) {
    claude.href = "https://claude.ai/customize/connectors?" + new URLSearchParams({
      modal: "add-custom-connector", connectorName: document.body.dataset.brand + " Insight", connectorUrl: endpoint.href,
    });
  }
  vscode.hidden = cursor.hidden = false;

  const copyStatus = document.getElementById("copy-status");
  for (const button of document.querySelectorAll("[data-copy]")) {
    button.hidden = false;
    button.addEventListener("click", async () => {
      const source = document.getElementById(button.dataset.copy);
      try {
        await navigator.clipboard.writeText(source.value);
        copyStatus.textContent = copyStatus.dataset.copied;
      } catch {
        source.select();
        copyStatus.textContent = copyStatus.dataset.failed;
      }
    });
  }

  for (const form of document.querySelectorAll("[data-endpoint]")) {
    form.querySelector("button").hidden = false;
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      const params = new FormData(form);
      const id = params.get("id");
      params.delete("id");
      const path = id === null ? form.dataset.endpoint : form.dataset.endpoint.replace("{id}", encodeURIComponent(id));
      const url = new URL(path, document.baseURI);
      for (const [name, value] of params) {
        if (value !== "") url.searchParams.set(name, value);
      }
      window.open(url.href, "_blank", "noopener");
    });
  }
})();
