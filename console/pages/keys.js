// API keys: how a program calls the platform. A key belongs to one identity and acts as it, never as more; it may be
// limited to some actions, and given a last day. The key itself is shown once, when it is made; after that a row
// shows how it ends. The API is the OpenAI Responses API, so the call shown is the one any client of it already makes.

import { keyRows, newKey, shownOnce } from "../components/keys.js";
import { top } from "../components/layout.js";
import { codeBlock, enhance } from "../components/rich.js";
import { all, may } from "../lib/api.js";
import { add, clear, h, icon } from "../lib/dom.js";
import { names } from "../lib/names.js";
import { again } from "../lib/route.js";

let made = null;                                 // the key just made, until the page has shown it once
const CALL = base => `curl ${base}/responses \\
  -H "Authorization: Bearer $HG_API_KEY" -H "Content-Type: application/json" \\
  -d '{"model": "default/shell/none/none", "input": "echo hello"}'`;
const SDK = base => `from openai import OpenAI

client = OpenAI(base_url="${base}", api_key="hg_…")
first = client.responses.create(model="default/shell/none/none", input="echo hello > notes.txt")
again = client.responses.create(model="default/shell/none/none", input="cat notes.txt",
                                previous_response_id=first.id)`;

export async function keys(main) {
  const [every, known] = await Promise.all([all("/v1/keys"), names()]);
  const found = every.filter(key => !key.revoked_at).reverse(), shown = made, base = `${location.origin}/v1`;      // newest first
  made = null;
  add(clear(main), top("API keys", "How a program calls the platform: it sends a key as Authorization: Bearer hg_…, and says what answers in model, as environment/harness/provider/model. A key acts as the identity it belongs to.",
    may("keys.write") && h("button", { class: "primary", onclick: () => newKey("/v1/keys", "A key acts as you, and does only what you may do.", key => { made = key; again(); }) }, icon("plus"), "New key")),
    shown && shownOnce(shown),
    found.length ? keyRows(found, key => `/v1/keys/${key.id}`, known, may("keys.delete")) : h("div", { class: "empty" }, "No key yet."),
    h("h2", {}, "Calling it"),
    h("div", { class: "text" }, codeBlock(CALL(base), "bash", true), codeBlock(SDK(base), "python", true)));
  enhance(main);
}
