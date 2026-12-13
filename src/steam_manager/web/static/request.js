// The server's JSON, asked for and sent. A refusal throws an Error carrying the server's reason.

// Why the server refused: its JSON's error or detail, else its text, as the guard's plain 403.
export async function reason(response) {
  const text = await response.text();
  try {
    const body = JSON.parse(text);
    if (typeof body.error === "string") return body.error;
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail) && body.detail[0]?.msg) return body.detail[0].msg;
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
