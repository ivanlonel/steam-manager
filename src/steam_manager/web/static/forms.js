// Every form[data-post] sends its fields to its address as JSON, then reloads the page, which
// shows the change. The button used gets the focus back; when it is now disabled, another in its
// row does, and when the change took its row away or renamed it, the first control of its
// section does. A form with data-confirm asks first, and a refusal shows its reason.
import { sendJSON } from "./request.js";

const FOCUS = "steam-manager:focus";
const MESSAGE = "steam-manager:message";
const error = document.getElementById("error");
const message = document.getElementById("message");

// The fields, the submitter's included; one a form names in data-arrays gives an array of numbers.
function fields(form, submitter) {
  const arrays = new Set((form.dataset.arrays ?? "").split(" "));
  const body = {};
  for (const [name, value] of new FormData(form, submitter)) {
    body[name] = arrays.has(name) ? [...(body[name] ?? []), Number(value)] : value;
  }
  return body;
}

for (const form of document.querySelectorAll("form[data-post]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      return;
    }
    try {
      const answer = await sendJSON("POST", form.dataset.post, fields(form, event.submitter));
      const section = form.closest("section[id]")?.id ?? "";
      const key = event.submitter?.dataset.key ?? "";
      sessionStorage.setItem(FOCUS, JSON.stringify({ key, section }));
      sessionStorage.setItem(MESSAGE, answer?.message ?? "");
      window.location.reload();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
    }
  });
}

const CONTROL = "input:not([type=hidden]):enabled, select:enabled, button:enabled";
const { key, section } = JSON.parse(sessionStorage.getItem(FOCUS) ?? "{}");
const said = sessionStorage.getItem(MESSAGE);
sessionStorage.removeItem(FOCUS);
sessionStorage.removeItem(MESSAGE);
const used = key && document.querySelector(`[data-key="${CSS.escape(key)}"]`);
const near = used?.disabled ? used.closest("li")?.querySelector("button:enabled") : used;
(near || (section && document.getElementById(section)?.querySelector(CONTROL)))?.focus();
if (said && message) {
  message.textContent = said;
  message.hidden = false;
}
