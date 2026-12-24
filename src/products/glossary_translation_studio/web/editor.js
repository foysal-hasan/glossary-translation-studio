// One document: its segments, what the memory offers for each, and the review.
import { action, busy, el } from "/static/common.js";
import { ORIGINS, PAGE, POLL_MS, STATES, api, download, failed, field, note, plural, show, soft } from "./tools.js";

const OPEN = ["new", "draft", "changes_requested"];
const TRIES = 8;

export async function openDocument(first, trail, me, here) {
  let doc = first, segments = [], active = null, filter = "", ended = true;
  const unsaved = new Map(); // What somebody typed and did not save, by segment. Loading the list again keeps it.
  const list = el("ol", { className: "segments" }), side = el("aside", { className: "side", ariaLabel: "Suggestions" }), head = el("div"), more = action("Show more", (e) => busy(e.target, "Loading…", load));
  const editor = el("div", { className: "editor" }, el("div", {}, list, more), side);
  const wanted = el("select", {}, ...Object.entries({ "": "All segments", ...STATES }).map(([value, textContent]) => el("option", { value, textContent })));
  wanted.onchange = () => { filter = wanted.value; reload().catch(failed); };

  async function load() {
    const page = await api(`/documents/${doc.id}/segments?limit=${PAGE}&after=${segments.at(-1)?.position ?? 0}` + (filter ? `&status=${filter}` : ""));
    if (!here()) return;
    segments = [...segments, ...page]; ended = page.length < PAGE;
    list.append(...page.map(segmentNode)); more.hidden = ended;
    if (!segments.length) list.append(el("li", { className: "soft", textContent: "No segments with this status." }));
  }
  async function reload(last = 0) { segments = []; active = null; list.replaceChildren(); editor.append(side); side.replaceChildren(soft("Choose a segment to see earlier translations, terms and its history.")); do await load(); while (here() && !ended && segments.at(-1).position < last); }

  // The whole document
  function renderHead() {
    const working = doc.task_status === "working", r = doc.task_result;
    const start = (path, text) => { const b = action(text, (e) => busy(e.target, "Starting…", async () => { doc = await api(`/documents/${doc.id}/${path}`, "POST", {}); renderHead(); follow(); })); b.disabled = working || !doc.waiting; return b; };
    const left = plural(doc.waiting, "segment");
    const state = [];
    if (working) state.push(note(doc.task === "fill" ? "Filling from the memory…" : `The AI is drafting. ${plural(r.drafted ?? 0, "segment")} done.`));
    if (doc.task === "fill" && doc.task_status === "ready") state.push(soft(`${plural(r.filled ?? 0, "segment")} filled from the memory. ${left} still empty.`));
    if (doc.task === "draft" && !working && r.drafted !== undefined) state.push(soft(`The AI drafted ${plural(r.drafted, "segment")}. ${left} still empty.`));
    if (doc.task_error) state.push(note(`This stopped: ${doc.task_error}`));
    if (r.rejected?.length) state.push(el("details", {}, el("summary", { textContent: `${plural(r.rejected.length, "AI draft")} broke a rule and ${r.rejected.length === 1 ? "was" : "were"} not used` }), el("ul", {}, ...r.rejected.map((x) => el("li", { textContent: `Segment ${x.position}: ${x.reasons.join(" ")}${x.target ? ` The draft was: ${x.target}` : ""}` })))));
    head.replaceChildren(el("h1", { textContent: doc.name }), soft(`${doc.approved.toLocaleString()} of ${plural(doc.segments, "segment")} approved.`),
      el("div", { className: "tools" }, start("fill", "Fill from memory"), start("draft", "Draft the rest with AI"), action("Export text", (e) => busy(e.target, "Preparing…", exportText)), field("Show", wanted)),
      el("small", { textContent: "“Draft with AI” sends the empty segments, their terms and similar translations to Anthropic." }), ...state);
  }
  function follow() {
    if (doc.task_status !== "working") return;
    setTimeout(async () => {
      if (!here()) return;
      try {
        doc = await api(`/documents/${doc.id}`);
        if (!here()) return;
        renderHead();
        if (doc.task_status === "working") follow(); else await reload(segments.at(-1)?.position);
      } catch (e) { failed(e); follow(); }
    }, POLL_MS);
  }
  async function exportText() {
    const open = doc.segments - doc.approved;
    if (open && !confirm(`${plural(open, "segment")} ${open === 1 ? "is" : "are"} not approved. Export anyway? Empty segments keep the source text.`)) return;
    const result = await api(`/documents/${doc.id}/export?allow_incomplete=true`);
    download(result.name, result.text);
  }
  async function counts() { doc = await api(`/documents/${doc.id}`); if (here()) renderHead(); }

  // One segment
  function segmentNode(s) {
    const box = el("textarea", { value: unsaved.get(s.id) ?? s.target, rows: Math.max(2, Math.ceil(s.source.length / 45)), maxLength: 6000, ariaLabel: `Translation of segment ${s.position}` });
    const node = el("li", { className: "segment" + (active === s.id ? " active" : "") });
    const dirty = () => box.value !== s.target, mine = s.translator.toLowerCase() === (me.email ?? "").toLowerCase();
    const replace = (fresh) => { unsaved.delete(s.id); segments = segments.map((x) => (x.id === fresh.id ? fresh : x)); const next = segmentNode(fresh); node.replaceWith(next); if (active === fresh.id) sideFor(fresh, next).catch(failed); counts().catch(failed); };
    const save = async () => (dirty() ? await api(`/segments/${s.id}`, "PUT", { target: box.value, version: s.version }) : s);
    const reason = el("input", { maxLength: 1000 });
    const decide = (path, text, className) => action(text, (e) => busy(e.target, "Saving…", async () => {
      const saved = await save();
      try { replace(await api(`/segments/${s.id}/${path}`, "POST", { version: saved.version, override: reason.value })); }
      catch (error) { if (saved !== s) replace(saved); throw error; }
    }), className);
    const saveButton = action("Save", (e) => busy(e.target, "Saving…", async () => replace(await save())));
    const row = el("div", { className: "row" }, el("span", { className: `state ${s.status}`, textContent: STATES[s.status] }), s.origin && el("small", { textContent: [ORIGINS[s.origin], s.score && s.score < 100 ? `${s.score}%` : "", s.translator].filter(Boolean).join(", ") }), saveButton);
    if (OPEN.includes(s.status)) row.append(decide("submit", "Submit for review", "main"));
    if (s.status === "in_review" && mine) row.append(el("small", { textContent: "A second person must review this. Invite one on the account page." }));
    const review = s.status === "in_review" && !mine ? [decide("approve", "Approve", "main"), action("Request changes", () => askForChanges(s, node, replace))] : [];
    row.append(...review);
    box.oninput = () => { saveButton.disabled = !dirty(); for (const b of review) b.disabled = dirty(); if (dirty()) unsaved.set(s.id, box.value); else unsaved.delete(s.id); };
    box.oninput();
    box.onfocus = () => { if (active !== s.id) { active = s.id; list.querySelector(".active")?.classList.remove("active"); node.classList.add("active"); sideFor(s, node).catch(failed); } };
    const errors = s.issues.some((i) => i.severity === "error" && i.rule !== "empty") && s.status !== "approved";
    node.append(el("span", { className: "soft", textContent: s.position }), highlighted(s), el("div", { className: "work" }, box, row, s.comment && el("small", { textContent: `Comment: ${s.comment}` }),
      s.issues.length > 0 && el("ul", { className: "issues" }, ...s.issues.map((i) => el("li", { className: i.severity, textContent: i.message }))), errors && field("Reason, if this is correct as it is", reason, "reason")));
    return node;
  }
  function askForChanges(s, node, replace) {
    if (node.querySelector(".changes")) return;
    const comment = el("input", { maxLength: 1000, required: true });
    const send = action("Send", (e) => busy(e.target, "Saving…", async () => { if (!comment.value.trim()) throw new Error("Say what should change."); replace(await api(`/segments/${s.id}/request-changes`, "POST", { version: s.version, comment: comment.value })); }));
    node.querySelector(".work").append(el("div", { className: "changes" }, field("What should change?", comment, "reason"), el("div", { className: "row" }, send)));
    comment.focus();
  }
  function highlighted(s) {
    const node = el("p"), text = s.source, lower = text.toLowerCase();
    const found = s.terms.map((t) => [lower.indexOf(t.source.toLowerCase()), t]).filter(([at]) => at >= 0).sort((a, b) => a[0] - b[0]);
    let at = 0;
    for (const [start, t] of found) {
      if (start < at) continue;
      const end = start + t.source.length;
      node.append(text.slice(at, start), el("mark", { textContent: text.slice(start, end), title: `Use: ${t.target}` })); at = end;
    }
    node.append(text.slice(at));
    return node;
  }

  // Beside the segment
  async function sideFor(s, node, tries = TRIES) {
    const wantedStill = () => here() && active === s.id;
    if (innerWidth <= 1000) node.append(side); // On a small screen the suggestions belong under the segment.
    if (tries === TRIES) side.replaceChildren(soft("Looking for earlier translations…"));
    const [found, history] = await Promise.all([api(`/segments/${s.id}/suggestions`), api(`/segments/${s.id}/history`)]);
    if (!wantedStill()) return;
    const use = (text) => action("Use", () => { const box = node.querySelector("textarea"); box.value = text; box.oninput(); box.focus(); });
    const hit = (label, m) => el("div", { className: "hit" }, el("strong", { textContent: label }), soft(m.source), el("p", { textContent: m.target }), use(m.target));
    const wait = found.meaning === "pending" && tries > 0, any = found.matches.length + found.similar.length;
    side.replaceChildren(el("h3", { textContent: `Segment ${s.position}: memory` }), ...found.matches.map((m) => hit(`${m.score}% same text${m.adapted ? ", numbers updated" : ""}`, m)), ...found.similar.map((m) => hit("Similar meaning", m)),
      wait ? soft("Looking for similar meaning…") : any ? "" : soft("No earlier translation is close enough."), found.matches.some((m) => m.score < 100) ? soft("Similar text can mean the opposite. Read it before you use it.") : "",
      el("h3", { textContent: "Terms" }), ...(s.terms.length ? s.terms.map((t) => el("p", {}, `${t.source}: `, el("strong", { textContent: t.target }), t.note ? ` (${t.note})` : "")) : [soft("No glossary terms here.")]),
      el("h3", { textContent: "History" }), ...(history.length ? history.map((h) => soft(`${new Date(h.created_at).toLocaleString()}: ${h.actor} ${h.action}${h.comment ? `. ${h.comment}` : ""}`)) : [soft("No changes yet.")]));
    if (wait) setTimeout(() => { if (wantedStill()) sideFor(s, node, tries - 1).catch(failed); }, POLL_MS);
  }

  renderHead();
  show(trail, head, editor);
  await reload();
  follow();
}
