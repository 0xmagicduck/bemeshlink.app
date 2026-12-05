  // ---------------------------------------------------------------------- help
  function helpView() {
    $("#help-states").innerHTML = Object.entries(STATE_HELP).map(([s, text]) =>
      `<div><dt>${pill(s)}</dt><dd>${esc(text)}</dd></div>`).join("");
    $("#help-glossary").innerHTML = Object.entries(GLOSSARY).map(([key, [name, text]]) =>
      `<div id="term-${key}"><dt>${esc(name)}</dt><dd>${esc(text)}</dd></div>`).join("");
  }
