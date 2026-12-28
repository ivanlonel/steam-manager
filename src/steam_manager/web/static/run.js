// The run a page shows: a sync, a Steam write, or a cloud copy's preview, export or import. While
// it goes on, the script asks the server for its parts once a second; the run goes on in the
// server when the page closes. While another profile's run goes on, it says so, and the page's
// starts wait for that run to end. A preview that waits for an answer shows the forms that give
// it. The page's main says in its data- attributes where its run is and what its runs are called.
// The page isn't loaded again when a run ends: that would lose what the user is typing or
// choosing, and the place of the focus.
import { getJSON, sendJSON } from "./request.js";

const { run, idle, named } = document.querySelector("main").dataset;
export const error = document.getElementById("error");
const section = document.getElementById("run");
const message = document.getElementById("state");
const asks = document.getElementById("asks"); // null on a page whose runs ask nothing
const stop = document.getElementById("stop");
let timer; // the one poll to come: a new one replaces it
let stopping = false; // a stop was asked, and the run hasn't ended yet
let going = !section.hidden; // a run went on since the page was made, or may have
let offered = null; // the number of the preview the page shows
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
  idle: () => idle,
  running: (what) => `${what} is running.`,
  ended: (what, code) => `${what} ended${code ? " with errors" : ""}.`,
  stopped: (what) => `${what} stopped.`,
  failed: (what) => `${what} failed.`,
};

// A part's count as the command's lines say it: "12 of 40", "12 of 40, failed", "12" or "done".
// One without a total that goes on and has counted nothing says nothing: its bar moves.
function counted(part) {
  if (part.total !== null) return `${part.done} of ${part.total}${part.failed ? ", failed" : ""}`;
  if (part.failed) return "failed";
  if (part.done) return String(part.done);
  return part.ended ? "done" : "";
}

// Bring the copies' lines what a run changes: the time of the last export, and what Remove asks.
async function renew() {
  const answer = await fetch(window.location.href);
  const page = new DOMParser().parseFromString(await answer.text(), "text/html");
  for (const line of document.querySelectorAll("[data-copy]")) {
    const now = page.querySelector(`[data-copy="${CSS.escape(line.dataset.copy)}"]`);
    if (!now) continue; // a command renamed or removed the copy meanwhile
    line.querySelector(".count").textContent = now.querySelector(".count").textContent;
    const { confirm } = now.querySelector("[data-confirm]").dataset;
    line.querySelector("[data-confirm]").dataset.confirm = confirm;
  }
}

export function show(state) {
  const running = state.state === "running";
  const elsewhere = !running && state.running !== null; // another profile's run
  const asked = asks !== null && state.asks !== null; // a preview waits for its answer
  const held = document.activeElement;
  going = running;
  let said = SAID[state.state](WHAT[state.what], state.code);
  if (asked) said = "The preview is ready: nothing is sent or changed until you go ahead.";
  if (elsewhere) said = `${named} is running for ${state.running}.`;
  if (message.textContent !== said) message.textContent = said;
  if (running || elsewhere || asked) section.hidden = false; // it came hidden: nothing had run
  if (asks) {
    asks.hidden = !asked;
    for (const box of asks.querySelectorAll("[name=number]")) box.value = state.asks;
  }
  for (const button of document.querySelectorAll("[data-start]")) {
    button.disabled = running || elsewhere;
  }
  if (asked && offered !== null && state.asks !== offered) {
    // Another tab's preview took the place of the one shown here. Go ahead can be used from the
    // next poll on: the second of two quick clicks would answer what the user hasn't read.
    asks.querySelector("[data-start]").disabled = true;
    later();
  }
  offered = state.asks;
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
  // What had the focus was just disabled or hidden, which would leave it nowhere.
  if (held?.matches(":disabled, [hidden] *")) section.focus();
}

export function later() {
  clearTimeout(timer);
  timer = setTimeout(poll, 1000);
}

export async function poll() {
  clearTimeout(timer);
  try {
    const state = await getJSON(`${run}/progress`);
    const ended = going && state.state !== "running";
    show(state);
    if (state.running !== null) later();
    if (asks && ended) await renew();
  } catch (failure) {
    error.textContent = failure.message;
  }
}

stop.addEventListener("click", async () => {
  error.textContent = "";
  stopping = true;
  stop.disabled = true;
  section.focus(); // a disabled button would leave it nowhere
  stop.textContent = "Stopping…";
  try {
    await sendJSON("POST", `${run}/stop`, {});
  } catch (failure) {
    stopping = false;
    error.textContent = failure.message;
  }
  await poll();
});

// What forms.js was refused can speak of a run or a preview that the page doesn't show yet.
document.addEventListener("refused", poll);

poll();
