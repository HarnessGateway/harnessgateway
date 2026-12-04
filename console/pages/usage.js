// Usage: what the platform's own work cost to run, as the infrastructure it is. Sandboxes reserve processors and
// memory for as long as they exist, use some of both, and send and receive bytes; what is kept is stored for as long
// as it is kept. Whoever reaches only their own is shown the work of their own sandboxes; what is kept is the
// organization's, and is shown to whoever reaches everyone's.

import { top } from "../components/layout.js";
import { get } from "../lib/api.js";
import { add, clear, h, icon } from "../lib/dom.js";
import { bytes, figure } from "../lib/format.js";

const day = date => date.toISOString().slice(0, 10);
const PERIODS = {
  "All time": () => "",
  "This month": () => `?start=${day(new Date()).slice(0, 8)}01`,
  "Today": () => `?start=${day(new Date())}`,
};
const KINDS = [["state", "sessions"], ["file", "uploads"], ["package", "packages"], ["record", "records"]];
const address = period => `#/usage/${period.toLowerCase().replace(/ /g, "-")}`;
/** An amount held over seconds, in the unit of time that makes it a number worth reading: [figure, unit]. */
const over = (amount, what) => amount >= 3600 ? [figure(amount / 3600), `${what}-hours`] : amount >= 60 ? [figure(amount / 60), `${what}-minutes`] : [figure(amount), `${what}-seconds`];
const said = pair => pair.join(" ");

export async function usage(main, params) {
  const period = Object.keys(PERIODS).find(name => address(name) === `#/usage/${params[0]}`) || "All time";
  const used = await get(`/v1/usage${PERIODS[period]()}`), everyones = used.scope === "all";
  const stat = (name, glyph, [value, unit], more) => h("div", { class: "stat" }, h("div", { class: "label" }, icon(glyph), name),
    h("div", { class: "value" }, value, unit && h("span", {}, unit)), h("div", { class: "muted small" }, more));
  add(clear(main), top("Usage", everyones ? "What this organization's sandboxes used, and what it keeps." : "What your own sandboxes used.",
    h("div", { class: "segment" }, Object.keys(PERIODS).map(name => h("button", { class: name === period ? "on" : "", onclick: () => { location.hash = address(name); } }, name)))),
    h("div", { class: "stats" },
      stat("CPU", "cpu", over(used.cpu_seconds, "CPU"), `Used. ${said(over(used.cpu_reserved_seconds, "CPU"))} reserved, by ${Number(used.sandboxes).toLocaleString()} sandbox${used.sandboxes === 1 ? "" : "es"} over ${said(over(used.sandbox_seconds, "sandbox"))}`),
      stat("Memory", "memory", over(used.memory_byte_seconds / 1e9, "GB"), `Used. ${said(over(used.memory_reserved_byte_seconds / 1e9, "GB"))} reserved`),
      stat("Network", "network", [bytes(used.network_in_bytes + used.network_out_bytes)], `${bytes(used.network_in_bytes)} in · ${bytes(used.network_out_bytes)} out, through the egress proxy`),
      everyones && stat("Storage", "storage", over(used.storage_byte_seconds / 1e9, "GB"),
        `${bytes(used.storage_bytes)} kept now: ${KINDS.map(([kind, label]) => `${bytes(used[`${kind}_bytes`])} ${label}`).join(" · ")}`)));
}
