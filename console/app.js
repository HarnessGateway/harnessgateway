// The console's shell: setting up and signing in, the sidebar, and a hash router that draws one page into <main>.
// On a desk the sidebar folds to a rail of icons; on a small screen it is a drawer, opened from a bar at the top.
// Plain JavaScript modules, no build step. Extensions add pages and ways to sign in, and replace nothing.
//
// The console is drawn from what the platform says the person signed in may do (GET /v1/me): a page is listed for
// whoever may read what it shows, and each page offers what changes something only to whoever may change it. The
// platform decides every one of those again when it is asked: hiding a button is a courtesy, never the rule.

import { dialog, toast } from "./components/feedback.js";
import { field } from "./components/layout.js";
import { call, del, get, may, put, session } from "./lib/api.js";
import { add, clear, h, icon } from "./lib/dom.js";
import { editions } from "./lib/editions.js";
import { small } from "./lib/screen.js";
import { keep, kept } from "./lib/storage.js";
import { chat } from "./pages/chat/index.js";
import { environments } from "./pages/environments.js";
import { harnesses } from "./pages/harnesses/index.js";
import { keys } from "./pages/keys.js";
import { providers } from "./pages/providers.js";
import { sessions } from "./pages/sessions.js";
import { usage } from "./pages/usage.js";

const own = (id, label, page, action) => ({ id, label, page, action, icon: id });
// Each page names the action that lists it. The three resources are opened by whoever may read them: whoever may
// only use one picks it in the chat's model line, and is shown nothing of how it is made.
const NAV = [
  ["", [own("chat", "Chat", chat, "responses.write")]],
  ["Resources", [own("providers", "Providers", providers, "providers.read"), own("environments", "Environments", environments, "environments.read"),
                 own("harnesses", "Harnesses", harnesses, "harnesses.read")]],
  ["Activity", [own("sessions", "Sessions", sessions, "sessions.read"), own("usage", "Usage", usage, "usage.read")]],
  ["Access", [own("keys", "API keys", keys, "keys.read")]],
];
const { pages, signIns, signOuts, refused } = await editions(new Set(NAV.flatMap(([, items]) => items.map(item => item.id))));
for (const added of pages) {                    // an extension's pages, each in the group it names
  const group = NAV.find(([name]) => name === added.group) || NAV[NAV.push([added.group, []]) - 1];
  group[1].push(added);
}
const PAGES = Object.fromEntries(NAV.flatMap(([, items]) => items).map(item => [item.id, item]));
const $ = id => document.getElementById(id);
const RAIL = "hg.nav.rail";                      // whether the sidebar is folded to its icons, in this browser
const LOGIN = "hgu_";                            // how a login's token begins: what signing in here gives
let signedIn = false, settingUp = false;

const listed = item => !item.action || [item.action].flat().some(may);       // a page names its action, or several: any of them lists it
/** Open or close the drawer the sidebar is on a small screen. */
const drawer = open => $("shell").classList.toggle("drawn", open);

/** Show the form a person signs in with; or, on an installation nobody has set up, the one that makes its first user. */
async function signIn(message = "") {
  signedIn = false;
  settingUp = await fetch("/v1/setup").then(answer => answer.json()).then(state => Boolean(state.needed), () => false);
  $("shell").hidden = true;
  $("signin").hidden = false;
  $("signin-lead").textContent = settingUp
    ? "Set up this installation: choose the name and the password of its first user, who is its admin."
    : "Sign in with your name and password.";
  $("signin-go").textContent = settingUp ? "Create the admin" : "Sign in";
  $("confirm").hidden = !settingUp;
  $("confirm").required = settingUp;
  $("password").autocomplete = settingUp ? "new-password" : "current-password";
  $("signin-ways").hidden = settingUp;             // the other ways in are for an installation that has people
  $("signin-error").textContent = message;
  $("signin-error").hidden = !message;
  $("password").value = $("confirm").value = "";
  ($("name").value ? $("password") : $("name")).focus();
}

async function start() {
  try {
    const me = await get("/v1/me");               // who is signed in, what they may do, and what this installation is
    const who = me.identity || {};
    Object.assign(session, { who: me.subject, name: who.name || me.subject, role: me.role || "", keyId: me.key, allows: new Set(me.allows) });
    $("whoami").textContent = session.name;
    $("whoami").title = session.role ? `${session.name} · ${session.role}` : session.name;
    $("about").textContent = `v${me.version} · isolation ${me.isolation}`;
    $("change-password").hidden = !(who.has_password && (session.key || "").startsWith(LOGIN));
  } catch (error) {
    session.key = null;
    return signIn(error.status === 401 ? "Sign in again: that sign-in has ended." : error.message);
  }
  signedIn = true;
  $("signin").hidden = true;
  $("shell").hidden = false;
  route();
}

async function route() {
  if (!signedIn) return;
  const [id, ...params] = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  const shown = NAV.map(([group, items]) => [group, items.filter(listed)]).filter(([, items]) => items.length);
  const current = PAGES[id] && listed(PAGES[id]) ? PAGES[id] : shown.length ? shown[0][1][0] : null;      // the first that is theirs
  add(clear($("nav")), shown.map(([group, items]) => [group && h("div", { class: "group" }, group),
    items.map(item => h("a", { href: `#/${item.id}`, class: item === current ? "on" : "", title: item.label }, icon(item.icon), h("span", {}, item.label)))]));
  $("bar-title").textContent = current ? current.label : "";
  drawer(false);                                  // a page was picked: the drawer has done its work
  const main = h("main", { id: "page" });         // a fresh element: nothing of the last page is left listening
  if ($("page").leave) $("page").leave();         // and a page that follows something stops following it
  $("page").replaceWith(main);
  if (!current) return void add(main, h("p", { class: "muted" }, "Nothing here is yours to use yet: ask whoever administers this installation."));
  try { await current.page(main, params); } catch (error) { add(clear(main), h("p", { class: "bad" }, error.message)); }
}

/** A user changes their own password, by giving the one they have. Their other sign-ins end. */
function changePassword() {
  const input = (name, complete) => h("input", { name, type: "password", required: true, autocomplete: complete });
  dialog("Change your password", [
    field("Your password now", input("current", "current-password")),
    field("New password", input("password", "new-password"), "8 characters or more"),
    field("New password again", input("again", "new-password")),
  ], "Change password", async form => {
    const read = name => form.elements[name].value;
    if (read("password") !== read("again")) throw new Error("The two new passwords are not the same.");
    await put("/v1/me/password", { current: read("current"), password: read("password") });
    toast("Your password is changed. Your other sign-ins have ended.");
  });
}

add($("nav-toggle"), icon("side"));
add($("menu"), icon("menu"));
$("signout").prepend(icon("signout"));
$("change-password").prepend(icon("keys"));
$("shell").classList.toggle("rail", kept(RAIL, false));
$("nav-toggle").addEventListener("click", () => {          // on a desk it folds the sidebar; on a small screen it closes the drawer
  if (small()) return drawer(false);
  keep(RAIL, $("shell").classList.toggle("rail"));
  $("nav-toggle").title = kept(RAIL, false) ? "Expand the sidebar" : "Collapse the sidebar";
});
$("nav-toggle").title = kept(RAIL, false) ? "Expand the sidebar" : "Collapse the sidebar";
$("menu").addEventListener("click", () => drawer(true));
$("nav-veil").addEventListener("click", () => drawer(false));
window.addEventListener("hg-menu", () => drawer(true));     // a page that fills the screen has its own way to the menu
$("change-password").addEventListener("click", changePassword);
$("signin").addEventListener("submit", async event => {
  event.preventDefault();
  const name = $("name").value.trim(), password = $("password").value;
  $("signin-go").disabled = true;
  try {
    if (settingUp && password !== $("confirm").value) throw new Error("The two passwords are not the same.");
    session.key = (await call("POST", settingUp ? "/v1/setup" : "/v1/login", { name, password })).token;
    await start();
  } catch (error) {
    $("signin-error").textContent = error.message;
    $("signin-error").hidden = false;
  } finally { $("signin-go").disabled = false; }
});
$("signout").addEventListener("click", async () => {      // a sign-in is ended where it was made, while its token is held
  await Promise.allSettled([...signOuts.map(end => end()), (session.key || "").startsWith(LOGIN) ? del("/v1/login") : null]);
  session.key = null;
  signIn();
});
window.addEventListener("hg-signed-out", () => { if (signedIn) { session.key = null; signIn("Sign in again: that sign-in has ended."); } });
window.addEventListener("hashchange", route);
add($("signin-ways"), signIns.map(way => h("a", { class: "way", href: way.href }, way.label)));     // each leads away,
refused.forEach(why => toast(why, true));
const arrived = /^#credential=(.+)$/.exec(location.hash);       // and comes back with a credential in the address:
if (arrived) {                                                  // it is taken, and the address no longer holds it
  session.key = decodeURIComponent(arrived[1]);
  history.replaceState(null, "", location.pathname + location.search);
}
session.key ? start() : signIn();
