// Choosing actions: what an API key is limited to, or a role allows. Each choice is an action the platform has
// (GET /v1/permissions), so nothing misspelt can be chosen. A pattern that is held already and is no single action
// (providers.*) stays a choice of its own, so that saving changes only what was ticked.
import { h } from "../lib/dom.js";

const VERBS = ["read", "write", "delete"];
/** Where a pattern stands among those of its noun: by its verb, one's own before everyone's, and a wildcard last. */
const place = pattern => {
  const [verb, scope] = pattern.slice(pattern.indexOf(".") + 1).split(":");
  return (VERBS.includes(verb) ? VERBS.indexOf(verb) : VERBS.length) * 2 + (scope ? 1 : 0);
};

/** Actions to tick, grouped by what they are done to. `offered` are the actions that may be chosen, and `held` the
 *  patterns chosen already. Gives the node, and `chosen()`: the patterns ticked, in order. */
export function scopes(offered, held = []) {
  const groups = new Map();
  for (const pattern of [...new Set([...held, ...offered])].sort()) {
    const noun = pattern.split(".")[0];
    groups.set(noun, [...(groups.get(noun) || []), pattern]);
  }
  const node = h("div", { class: "scopes" }, [...groups].map(([noun, patterns]) => h("div", { class: "scope" },
    h("span", { class: "muted small mono" }, noun),
    h("div", {}, patterns.sort((a, b) => place(a) - place(b)).map(pattern => h("label", { class: "small", title: pattern },
      h("input", { type: "checkbox", name: "scope", value: pattern, checked: held.includes(pattern) }), pattern.slice(noun.length + 1)))))));
  return { node, chosen: () => [...node.querySelectorAll("input:checked")].map(box => box.value) };
}
