// A page's preset menu. Save puts what the page shows in the open preset; Save as asks before
// it replaces another; Rename and Delete change the open one. Each then opens the address the
// server answers in place of this page, so that Back never shows the menu from before the change;
// Rename keeps this page's address, changes and all, under the new name.
// The page tells what it shows and, when a box holds something not applied yet, why not to save.
import { sendAsking, sendJSON } from "./request.js";

const menu = document.getElementById("presetting");
const summary = document.querySelector("#presets summary");
const error = document.getElementById("error");

// Back can show a page from the browser's memory, its menu from before a preset was saved,
// renamed or deleted since, and its rows from before a run: ask for it again.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) {
    window.location.reload();
  }
});

// Say that the page no longer shows the open preset as it was saved.
export function markChanged() {
  if (menu.dataset.opened && !summary.textContent.endsWith(" (changed)")) {
    summary.textContent += " (changed)";
  }
}

// This page's address under the name the server answers.
function renamed(go) {
  const here = new URLSearchParams(window.location.search);
  here.set("preset", new URL(go, window.location.href).searchParams.get("preset"));
  return `${window.location.pathname}?${here}`;
}

// current() is the preset the page shows; pending() says why it can't be saved yet, or null.
export function presetMenu({ current, pending }) {
  const { kind, report, opened } = menu.dataset;
  menu.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter;
    const action = button.value;
    const saving = action === "save" || action === "save-as";
    error.textContent = "";
    const problem = saving ? pending() : null;
    if (problem) {
      error.textContent = problem;
      return;
    }
    if (action === "delete" && !window.confirm(`Delete the preset ${opened}?`)) {
      return;
    }
    const typed = menu.elements.name.value;
    const body = { kind, report, name: action === "save-as" ? typed : opened };
    if (saving) Object.assign(body, { preset: current(), replace: action === "save" });
    if (action === "rename") body.new = typed;
    const url = menu.dataset[saving ? "save" : action];
    button.disabled = true;
    try {
      const answer =
        action === "save-as" ? await sendAsking(url, body) : await sendJSON("POST", url, body);
      if (answer) {
        window.location.replace(action === "rename" ? renamed(answer.go) : answer.go);
        return;
      }
    } catch (failure) {
      error.textContent = failure.message;
    }
    button.disabled = false;
  });
}
