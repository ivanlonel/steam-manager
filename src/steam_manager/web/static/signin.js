// The Sign-in section signs the profile in by a QR code, or by the account name and password
// with a Steam Guard code or approval, each a series of requests the server answers by asking
// Steam. While a sign-in waits for its owner, it polls every interval Steam gave; signed in, the
// page reloads and says so. A pasted token and the sign-out are form[data-post] forms. An error
// shows in #error, stops the polls and lets a sign-in begin again, as Cancel does.
import { sendJSON } from "./request.js";

const MESSAGE = "steam-manager:message"; // where forms.js finds what to say after a reload
const CANCELLED = "Another tab cancelled the sign-in."; // this one's Cancel ignores the answer
const PASSWORD_ELSEWHERE = "Another tab began a sign-in by password."; // the code shown is dead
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
const cancel = document.getElementById("signin-cancel");
const starts = [qr, password.querySelector("button")];
let timer; // the one poll to come: a new one replaces it
let interval = 5; // the seconds Steam asked to leave between polls
let shown = 0; // the number of the code shown: each has its own address, so the browser fetches it
let current = 0; // the sign-in going on: only an error of a poll for an older one shows

// Nothing of a sign-in shows any more, and no poll is to come.
function cleared() {
  clearTimeout(timer);
  current += 1;
  scan.hidden = approve.hidden = code.hidden = cancel.hidden = true;
  error.textContent = "";
  message.textContent = "";
}

function waits() {
  cleared();
  cancel.hidden = false;
  for (const button of starts) button.disabled = true;
}

function failed(failure) {
  cleared();
  error.textContent = failure.message;
  for (const button of starts) button.disabled = false;
}

// A password sign-in, its code sent or its approval given, waits for Steam to say so.
function confirming() {
  message.textContent = "Waiting for Steam to confirm the sign-in…";
  poll();
}

function showCode(number) {
  shown = number;
  image.src = `${base}/signin/qr.svg?shown=${shown}`;
  scan.hidden = false;
}

function signedIn(answer) {
  sessionStorage.setItem(MESSAGE, answer.message);
  window.location.reload();
}

function poll() {
  clearTimeout(timer);
  const polled = current;
  timer = setTimeout(async () => {
    try {
      const answer = await sendJSON("POST", `${base}/signin/poll`, {});
      // Even cancelled meanwhile: the approval was kept before Cancel came.
      if (answer.state === "signed-in") {
        signedIn(answer);
        return;
      }
      if (polled !== current) return;
      // Renewed by this poll or another tab's, or begun again there.
      if (!scan.hidden && answer.qr && answer.qr !== shown) showCode(answer.qr);
      // Replaced by a password sign-in begun in another tab, which this one keeps polling for.
      if (!scan.hidden && answer.password) {
        scan.hidden = true;
        message.textContent = PASSWORD_ELSEWHERE;
      }
      poll();
    } catch (failure) {
      if (polled === current) failed(failure);
      else error.textContent = failure.message; // such as an approval Steam wouldn't end
    }
  }, interval * 1000);
}

qr.addEventListener("click", async () => {
  waits();
  const begun = current; // cancelled or begun again meanwhile, its answer is ignored
  try {
    const answer = await sendJSON("POST", `${base}/signin/qr`, {});
    if (begun !== current) return;
    if (answer.state === "cancelled") throw new Error(CANCELLED);
    ({ interval } = answer);
    showCode(answer.qr);
    poll();
  } catch (failure) {
    if (begun === current) failed(failure);
  }
});

password.addEventListener("submit", async (event) => {
  event.preventDefault();
  waits();
  const begun = current; // cancelled or begun again meanwhile, its answer is ignored
  const body = Object.fromEntries(new FormData(password));
  password.elements.password.value = ""; // the page keeps no password once it is sent
  try {
    const answer = await sendJSON("POST", `${base}/signin/password`, body);
    if (begun !== current) return;
    if (answer.state === "cancelled") throw new Error(CANCELLED);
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
    confirming(); // an approval alone, or nothing to confirm: Steam says when it is done
  } catch (failure) {
    if (begun === current) failed(failure);
  }
});

code.addEventListener("submit", async (event) => {
  event.preventDefault();
  const typed = code.elements.code;
  const sent = current; // cancelled meanwhile, its answer is ignored
  error.textContent = "";
  try {
    await sendJSON("POST", `${base}/signin/code`, { code: typed.value });
    if (sent !== current) return;
    code.hidden = approve.hidden = true;
    confirming();
  } catch (failure) {
    if (sent !== current) return;
    // A wrong code can be typed again; a sign-in that ended can begin again.
    error.textContent = failure.message;
    for (const button of starts) button.disabled = false;
  } finally {
    typed.value = "";
  }
});

approved.addEventListener("click", () => {
  code.hidden = true;
  confirming();
});

cancel.addEventListener("click", async () => {
  cleared();
  for (const button of starts) button.disabled = false;
  try {
    const answer = await sendJSON("POST", `${base}/signin/cancel`, {});
    if (answer?.state === "signed-in") signedIn(answer); // another tab's poll kept it first
  } catch (failure) {
    error.textContent = failure.message;
  }
});
