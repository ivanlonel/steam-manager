// The Sync page starts a sync or a full catalog fetch, and stops it. While one runs, it asks the
// server for its parts once a second; the run goes on in the server when the page closes. While
// another profile's run goes on, it says so, and its starts wait for that run to end.
import { getJSON, sendJSON } from "./request.js";

const base = document.querySelector("main").dataset.base;
const error = document.getElementById("error");
const message = document.getElementById("message");
const stop = document.getElementById("stop");
const starts = document.querySelectorAll("#start button, #catalog button");
let timer; // the one poll to come: a new one replaces it
let stopping = false; // a stop was asked, and the run hasn't ended yet
const WHAT = {
  sync: "The sync",
  catalog: "The full catalog fetch",
  apps: "The sync of chosen apps",
  write: "The Steam write",
  category: "The Steam write",
  preview: "The preview",
  export: "The export",
  import: "The import",
};
const SAID = {
  idle: () => "No sync has run since the server started.",
  running: (what) => `${what} is running.`,
  ended: (what, code) => `${what} ended${code ? " with errors" : ""}.`,
  stopped: (what) => `${what} stopped.`,
  failed: (what) => `${what} failed.`,
};

// A part's count as the command's lines say it: "12 of 40", "12 of 40, failed", "12" or "done".
function counted(part) {
  if (part.total !== null) return `${part.done} of ${part.total}${part.failed ? ", failed" : ""}`;
  if (part.failed) return "failed";
  return part.done || !part.ended ? String(part.done) : "done";
}

function show(state) {
  const running = state.state === "running";
  const elsewhere = !running && state.running !== null; // another profile's run
  const said = elsewhere
    ? `A sync or a Steam write is running for ${state.running}.`
    : SAID[state.state](WHAT[state.what], state.code);
  if (message.textContent !== said) message.textContent = said;
  for (const button of starts) button.disabled = running || elsewhere;
  if (!running) stopping = false;
  stop.disabled = !running || stopping;
  stop.textContent = stopping ? "Stopping…" : "Stop";
  document.getElementById("parts").replaceChildren(
    ...state.parts.map((part) => {
      const item = document.createElement("li");
      const bar = document.createElement("progress");
      bar.setAttribute("aria-label", part.name);
      if (part.total !== null) {
        bar.max = part.total;
        bar.value = part.done;
      } else if (part.ended) {
        bar.max = 1;
        bar.value = 1;
      }
      const name = document.createElement("span");
      name.textContent = part.name;
      const count = document.createElement("span");
      count.textContent = counted(part);
      item.append(name, bar, count);
      return item;
    }),
  );
  document.getElementById("summary").textContent = state.summary.join("\n");
  document.getElementById("profile-link").hidden = state.code !== 1;
  document.getElementById("notes").textContent = state.notes.join("\n");
}

function later() {
  clearTimeout(timer);
  timer = setTimeout(poll, 1000);
}

async function poll() {
  clearTimeout(timer);
  try {
    const state = await getJSON(`${base}/sync/progress`);
    show(state);
    if (state.running !== null) later();
  } catch (failure) {
    error.textContent = failure.message;
  }
}

async function start(path, body) {
  error.textContent = "";
  for (const button of starts) button.disabled = true;
  try {
    show(await sendJSON("POST", `${base}/sync/${path}`, body));
    later();
  } catch (failure) {
    error.textContent = failure.message;
    await poll();
  }
}

document.getElementById("start").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = new FormData(event.target);
  start("run", {
    steps: form.getAll("steps"),
    force: form.has("force"),
    catalog_reviews: form.has("catalog_reviews"),
    augmented_all: form.has("augmented_all"),
  });
});

document.getElementById("catalog").addEventListener("submit", (event) => {
  event.preventDefault();
  if (window.confirm("Fetch a full entry for every app the catalog lists? It takes hours.")) {
    start("catalog", { force: new FormData(event.target).has("force") });
  }
});

stop.addEventListener("click", async () => {
  error.textContent = "";
  stopping = true;
  stop.disabled = true;
  stop.textContent = "Stopping…";
  try {
    await sendJSON("POST", `${base}/sync/stop`, {});
  } catch (failure) {
    stopping = false;
    error.textContent = failure.message;
  }
  await poll();
});

poll();
