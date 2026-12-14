// The Sign-in section signs the profile in by a QR code, or by the account name and password
// with a Steam Guard code or approval, each a series of requests the server answers by asking
// Steam. While a sign-in waits for its owner, it polls every interval Steam gave; signed in, the
// page reloads and says so. A pasted token and the sign-out are form[data-post] forms. An error
// shows in #error, stops the polls and lets a sign-in begin again.
import { sendJSON } from "./request.js";

const MESSAGE = "steam-manager:message"; // where forms.js finds what to say after a reload
const base = document.getElementById("signin").dataset.base;
const error = document.getElementById("error");
const message = document.getElementById("message");
const qr = document.getElementById("signin-qr");
const scan = document.getElementById("signin-scan");
const image = document.getElementById("signin-image");
const password = document.getElementById("signin-password");
const code = document.getElementById("signin-code");
const approved = document.getElementById("signin-approved");
const approve = document.getElementById("signin-approve");
const starts = [qr, password.querySelector("button")];
let timer; // the one poll to come: a new one replaces it
let interval = 5; // the seconds Steam asked to leave between polls
let shown = 0; // the codes shown: a renewed one gets a new address, so the browser fetches it

function waits() {
  clearTimeout(timer);
  error.textContent = "";
  message.textContent = "";
  for (const button of starts) button.disabled = true;
}

function failed(failure) {
  clearTimeout(timer);
  scan.hidden = approve.hidden = code.hidden = true;
  error.textContent = failure.message;
  for (const button of starts) button.disabled = false;
}

function showCode() {
  shown += 1;
  image.src = `${base}/signin/qr.svg?shown=${shown}`;
  scan.hidden = false;
}

function poll() {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    try {
      const answer = await sendJSON("POST", `${base}/signin/poll`, {});
      if (answer.state === "signed-in") {
        sessionStorage.setItem(MESSAGE, answer.message);
        window.location.reload();
        return;
      }
      if (answer.state === "renewed") showCode();
      poll();
    } catch (failure) {
      failed(failure);
    }
  }, interval * 1000);
}

qr.addEventListener("click", async () => {
  waits();
  try {
    ({ interval } = await sendJSON("POST", `${base}/signin/qr`, {}));
    showCode();
    poll();
  } catch (failure) {
    failed(failure);
  }
});

password.addEventListener("submit", async (event) => {
  event.preventDefault();
  waits();
  const body = Object.fromEntries(new FormData(password));
  password.elements.password.value = ""; // the page keeps no password once it is sent
  try {
    const answer = await sendJSON("POST", `${base}/signin/password`, body);
    interval = answer.interval;
    approve.textContent = answer.approval ?? "";
    approve.hidden = !answer.approval;
    if (answer.state === "code") {
      // Offered an approval too, the app asks for it while this asks for the code.
      document.getElementById("signin-code-label").textContent = answer.label;
      approved.hidden = !answer.approval;
      code.hidden = false;
      code.elements.code.focus();
      return;
    }
    poll(); // an approval alone, or nothing to confirm: Steam says when it is done
  } catch (failure) {
    failed(failure);
  }
});

code.addEventListener("submit", async (event) => {
  event.preventDefault();
  const typed = code.elements.code;
  error.textContent = "";
  try {
    await sendJSON("POST", `${base}/signin/code`, { code: typed.value });
    code.hidden = approve.hidden = true;
    poll();
  } catch (failure) {
    // A wrong code can be typed again; a sign-in that ended can begin again.
    error.textContent = failure.message;
    for (const button of starts) button.disabled = false;
  } finally {
    typed.value = "";
  }
});

approved.addEventListener("click", () => {
  code.hidden = true;
  poll();
});
