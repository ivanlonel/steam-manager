// The Sync page starts a sync or a full catalog fetch, and stops it. While one runs, it asks the
// server for its parts once a second; the run goes on in the server when the page closes.
import { getJSON, sendJSON } from "./request.js";

const base = document.querySelector("main").dataset.base;
const error = document.getElementById("error");
const message = document.getElementById("message");
const stop = document.getElementById("stop");
const starts = document.querySelectorAll("#start button, #catalog button");
const WHAT = { sync: "The sync", catalog: "The full catalog fetch", apps: "The sync of chosen apps" };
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
  const said = SAID[state.state](WHAT[state.what], state.code);
  if (message.textContent !== said) message.textContent = said;
  const running = state.state === "running";
  for (const button of starts) button.disabled = running;
  stop.disabled = !running;
  document.getElementById("parts").replaceChildren(
    ...state.parts.map((part) => {
      const item = document.createElement("li");
      const bar = document.createElement("progress");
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
  document.getElementById("notes").textContent = state.notes.join("\n");
}

async function poll() {
  try {
    const state = await getJSON(`${base}/sync/progress`);
    show(state);
    if (state.state === "running") setTimeout(poll, 1000);
  } catch (failure) {
    error.textContent = failure.message;
  }
}

async function start(path, body) {
  error.textContent = "";
  for (const button of starts) button.disabled = true;
  try {
    show(await sendJSON("POST", `${base}/sync/${path}`, body));
    setTimeout(poll, 1000);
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
  stop.disabled = true;
  try {
    await sendJSON("POST", `${base}/sync/stop`, {});
  } catch (failure) {
    error.textContent = failure.message;
  }
  await poll();
});

poll();
