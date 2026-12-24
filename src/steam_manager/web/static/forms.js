// Every form[data-post] sends its fields to its address as JSON, then reloads the page, which
// shows the change, or opens the address its answer names in go, else its data-go, instead.
// The first the page shows with the used button's data-key gets the focus: the button itself, or
// the run it started. When it is now disabled, another in its row does, and when the change took
// its row away or renamed it, the first control of its section does. A form with data-confirm asks
// first, and so does one whose answer holds a question: a Steam write's preview. A refusal shows
// its reason, empties the form's password and file boxes and is told to run.js. An answer's
// message shows on the page that opens next: this one again when no app was to change. The button
// used stays disabled while its request runs: a double click on Down would move a status twice. A
// form with data-preview sends what the form of that id asked the page for, so it refuses while
// that one's boxes hold something else.
import { sendAsking } from "./request.js";

const FOCUS = "steam-manager:focus";
const MESSAGE = "steam-manager:message";
const error = document.getElementById("error");
const message = document.getElementById("message");

// The fields, the submitter's included; one a form names in data-arrays gives an array of numbers,
// and a chosen file its text: of its first 64 KB, more than a key takes, since a wrong choice can
// hold gigabytes. They are all taken before the first wait, whatever changes in the form after.
async function fields(form, submitter) {
  const arrays = new Set((form.dataset.arrays ?? "").split(" "));
  const body = {};
  for (const [name, value] of new FormData(form, submitter)) {
    const text = value instanceof File ? await value.slice(0, 65536).text() : value;
    body[name] = arrays.has(name) ? [...(body[name] ?? []), Number(text)] : text;
  }
  return body;
}

// Whether a box of the form with this id was changed since the page came; no id names none.
function edited(id) {
  const boxes = id ? document.getElementById(id).querySelectorAll("input") : [];
  return [...boxes].some((box) => box.value !== box.defaultValue);
}

// Let the button be used again, where the user left it.
function release(button) {
  if (button) {
    button.disabled = false;
    button.focus();
  }
}

for (const form of document.querySelectorAll("form[data-post]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (edited(form.dataset.preview)) {
      error.textContent = "preview the order first";
      return;
    }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      return;
    }
    const button = event.submitter;
    const body = fields(form, button); // before it is disabled, which would leave its value out
    error.textContent = "";
    message.textContent = "";
    if (button) {
      button.disabled = true;
    }
    try {
      const answer = await sendAsking(form.dataset.post, await body);
      if (answer === false) {
        release(button);
        return;
      }
      const go = answer?.apps === 0 ? null : (answer?.go ?? form.dataset.go);
      sessionStorage.setItem(MESSAGE, answer?.message ?? "");
      if (go) {
        window.location.assign(go);
        return;
      }
      const section = form.closest("section[id]")?.id ?? "";
      const key = button?.dataset.key ?? "";
      sessionStorage.setItem(FOCUS, JSON.stringify({ key, section }));
      window.location.reload();
    } catch (failure) {
      error.textContent = failure.message;
      for (const secret of form.querySelectorAll("input[type=password], input[type=file]")) {
        secret.value = ""; // the page keeps no key or token it was refused
      }
      release(button);
      document.dispatchEvent(new Event("refused"));
    }
  });
}

// Back can show a page as it was left, from the browser's memory: after a run it started, its
// lists would be the old ones, and the button used still disabled. So would those of a page
// marked data-fresh, whatever ran since.
window.addEventListener("pageshow", (event) => {
  if (event.persisted && document.querySelector("form[data-go], [data-fresh]")) {
    window.location.reload();
  }
});

const CONTROL = "input:not([type=hidden]):enabled, select:enabled, button:enabled";
const { key, section } = JSON.parse(sessionStorage.getItem(FOCUS) ?? "{}");
const said = sessionStorage.getItem(MESSAGE);
sessionStorage.removeItem(FOCUS);
sessionStorage.removeItem(MESSAGE);
const used =
  key && document.querySelector(`[data-key="${CSS.escape(key)}"]:not([hidden], [hidden] *)`);
const near = used?.disabled ? used.closest("li")?.querySelector("button:enabled") : used;
(near || (section && document.getElementById(section)?.querySelector(CONTROL)))?.focus();
if (said) {
  message.textContent = said;
}
