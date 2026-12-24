// The Sync page's forms start a sync or a full catalog fetch; run.js shows it and stops it.
import { sendJSON } from "./request.js";
import { error, later, poll, show } from "./run.js";

const { run } = document.querySelector("main").dataset;

async function start(path, body) {
  error.textContent = "";
  for (const button of document.querySelectorAll("[data-start]")) button.disabled = true;
  try {
    show(await sendJSON("POST", `${run}/${path}`, body));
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
