"use strict";

const plugCard = ({ name, state, detail }) => {
  const card = document.createElement("article");
  card.className = "plug-card";
  card.tabIndex = 0;
  const title = document.createElement("h4");
  title.textContent = name;
  const status = document.createElement("p");
  status.className = "plug-state";
  status.textContent = state;
  card.append(title, status);
  if (detail) {
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent = detail;
    card.append(note);
  }
  return card;
};

fetch("/plugs.json", { method: "GET" })
  .then((response) => {
    if (!response.ok) throw new Error("Could not load plug status.");
    return response.json();
  })
  .then((data) => {
    document.getElementById("plugs-checked-at").textContent =
      `(checked when the screen started, ${data.installed.checked_at})`;
    document.getElementById("installed-plugs").replaceChildren(
      ...data.installed.plugs.map(plugCard),
    );
    document.getElementById("kit-plugs").replaceChildren(
      ...data.this_kit.map(plugCard), ...data.agent_reported.map(plugCard),
    );
  })
  .catch(() => {
    const error = document.getElementById("plugs-error");
    error.textContent = "Plug status could not be loaded.";
    error.hidden = false;
  });
