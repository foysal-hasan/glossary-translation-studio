// Small parts that every view of the studio uses.
import { $, action, api as call, busy, el, say } from "/static/common.js";

export const PAGE = 50, POLL_MS = 1200;
export const STATES = { new: "Not translated", draft: "Draft", in_review: "In review", changes_requested: "Changes requested", approved: "Approved" };
export const ORIGINS = { human: "written by hand", ai: "drafted by AI", "memory-exact": "exact memory match", "memory-adapted": "memory, numbers updated", "memory-fuzzy": "similar memory match" };

export const api = (path, ...rest) => call("/glossary-translation-studio" + path, ...rest);
export const soft = (textContent) => el("p", { className: "soft", textContent });
export const note = (textContent) => el("p", { className: "note", textContent });
export const plural = (n, one, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;
export const show = (...nodes) => $("main").replaceChildren(...nodes.filter(Boolean));
export const field = (text, input, className = "") => el("label", { className }, text, input);
export const link = (href, textContent) => el("a", { href, textContent });

export function form(className, submitText, onsubmit, ...parts) {
  const node = el("form", { className }, ...parts, el("div", {}, el("button", { textContent: submitText, className: "main" })));
  node.onsubmit = (event) => { event.preventDefault(); busy(event.submitter, "Working…", onsubmit); };
  return node;
}
export function table(heads, rows) {
  const cells = (tag, row) => el("tr", {}, ...row.map((cell) => el(tag, {}, cell ?? "")));
  return el("div", { className: "scroll" }, el("table", {}, el("thead", {}, cells("th", heads)), el("tbody", {}, ...rows.map((row) => cells("td", row)))));
}
// A list that grows with a button. `path` gives the newest items first.
export async function pages(path, heads, toRow, empty) {
  const box = el("div");
  let items = [];
  const load = async () => {
    const page = await api(`${path}?limit=${PAGE}${items.length ? `&before=${items.at(-1).id}` : ""}`);
    items = [...items, ...page];
    const more = page.length === PAGE && action("Show older", (e) => busy(e.target, "Loading…", load));
    box.replaceChildren(items.length ? table(heads, items.map(toRow)) : soft(empty), ...(more ? [more] : []));
  };
  await load();
  return box;
}
export async function read(input) {
  const file = input.files[0];
  try { return new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
  catch { throw new Error(`${file.name} is not UTF-8 text. Save it as UTF-8 first.`); }
}
export function download(name, text) {
  const a = el("a", { href: URL.createObjectURL(new Blob([text], { type: "text/plain" })), download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
export const failed = (e) => say(e.message, true);
