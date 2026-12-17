// The server's JSON, asked for and sent. A refusal throws an Error carrying the server's reason.

// Why the server refused: its JSON's error or detail, else its text, as the guard's plain 403.
export async function reason(response) {
  const text = await response.text();
  try {
    const body = JSON.parse(text);
    if (typeof body.error === "string") return body.error;
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // Not JSON: the text itself is the reason.
  }
  return text.trim() || `${response.status} ${response.statusText}`;
}

async function answer(response) {
  if (!response.ok) {
    throw new Error(await reason(response));
  }
  return response.status === 204 ? null : response.json();
}

export async function getJSON(url, params = {}) {
  return answer(await fetch(`${url}?${new URLSearchParams(params)}`));
}

export async function sendJSON(method, url, body) {
  return answer(
    await fetch(url, {
      method,
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  );
}

// Send a change the server may ask about first, and once the user agrees, send it again: for the
// apps the answer names, when it does, since a filter could keep others by then. A match of a
// wishlist category names those to take out too, a new category or tag is created only as it said,
// and a tag goes by the number it gave. False when the user doesn't agree.
export async function sendAsking(url, asked) {
  const answer = await sendJSON("POST", url, asked);
  if (!answer?.question) return answer;
  if (!window.confirm(answer.question)) return false;
  const { appids, out, create, tag, tagid } = answer;
  const same = appids
    ? { ...asked, appids, out, create, tag, tagid, grid: null, where: "" }
    : asked;
  return sendJSON("POST", url, { ...same, apply: true });
}
