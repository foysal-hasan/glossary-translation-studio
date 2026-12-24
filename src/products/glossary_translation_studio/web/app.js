import { $, action, busy, el, say, showUser } from "/static/common.js";
import { openDocument } from "./editor.js";
import { ORIGINS, POLL_MS, STATES, api, download, failed, field, form, link, note, pages, plural, read, show, soft, table } from "./tools.js";

const VIEWS = { documents, glossary, memory, quality };
let project = null, visit = 0;

// Projects
async function projects() {
  const name = el("input", { required: true, maxLength: 200 });
  const from = el("input", { required: true, value: "en", maxLength: 30, autocomplete: "off" }), to = el("input", { required: true, maxLength: 30, placeholder: "es or pt-BR", autocomplete: "off" });
  const open = (p) => { location.hash = `#project/${p.id}/documents`; };
  const list = await pages("/projects", ["Project", "Languages", "Added"], (p) => [link(`#project/${p.id}/documents`, p.name), `${p.source_lang} to ${p.target_lang}`, new Date(p.created_at).toLocaleDateString()], "No projects yet. Create the first one below, or look at the sample.");
  return [el("h1", { textContent: "Translation projects" }), soft("A project is one pair of languages with its glossary, its memory of approved sentences and its documents. Everyone in your organization can work on it."), list,
    el("h3", { textContent: "New project" }),
    form("stack", "Create project", async () => open(await api("/projects", "POST", { name: name.value, source_lang: from.value.trim(), target_lang: to.value.trim() })), field("Name", name), field("Translate from (language code)", from), field("Translate to (language code)", to)),
    el("div", { className: "row" }, action("Open the sample project", (e) => busy(e.target, "Loading…", async () => open(await api("/projects/sample", "POST")))))];
}

// Documents
async function documents(p) {
  const name = el("input", { required: true, maxLength: 200 }), text = el("textarea", { required: true, rows: 8, maxLength: 1000000 }), file = el("input", { type: "file", accept: ".txt,.md,text/plain" });
  file.onchange = async () => { try { text.value = await read(file); name.value = file.files[0].name; say(""); } catch (e) { failed(e); } };
  const list = await pages(`/projects/${p.id}/documents`, ["Document", "Approved", "Added", ""], (d) => [link(`#document/${d.id}`, d.name), `${d.approved.toLocaleString()} of ${plural(d.segments, "segment")}`, new Date(d.created_at).toLocaleDateString(),
    action("Delete", (e) => { if (confirm(`Delete “${d.name}” and its translations? Approved sentences stay in the memory.`)) busy(e.target, "Deleting…", async () => { await api(`/documents/${d.id}`, "DELETE"); await render(); }); })], "No documents yet. Add the first one below.");
  return [el("h1", { textContent: "Documents" }), list, el("h3", { textContent: "Add a document" }),
    form("stack", "Add document", async () => { location.hash = `#document/${(await api(`/projects/${p.id}/documents`, "POST", { name: name.value, text: text.value })).id}`; }, field("Text file, if you have one", file, "file"), field("Name", name), field("Text", text))];
}

// Glossary
async function glossary(p) {
  const base = `/projects/${p.id}/terms`, make = (props = {}) => el("input", { maxLength: 200, ...props });
  const source = make({ required: true }), target = make({ required: true }), forbidden = make({ maxLength: 2000, placeholder: "separate with ;" }), remark = make({ maxLength: 500 });
  const file = el("input", { type: "file", accept: ".csv", required: true });
  const list = await pages(base, ["Term", "Translation", "Forbidden", "Note", ""], (t) => [t.source, el("strong", { textContent: t.target }), t.forbidden.join(", "), t.note, action("Delete", (e) => busy(e.target, "Deleting…", async () => { await api(`${base}/${t.id}`, "DELETE"); await render(); }))], "No terms yet.");
  return [el("h1", { textContent: "Glossary" }), soft("A translation that misses a required term, or uses a forbidden one, cannot be approved without a written reason. Saving a term again replaces it."),
    form("tools", "Save term", async () => { await api(base, "PUT", { source: source.value, target: target.value, forbidden: forbidden.value.split(";").map((f) => f.trim()).filter(Boolean), note: remark.value }); await render(); return "Term saved."; }, field("Term", source), field("Required translation", target), field("Forbidden translations", forbidden), field("Note", remark)),
    form("tools", "Import CSV", async () => { const { imported } = await api(`/projects/${p.id}/glossary`, "POST", { text: await read(file) }); await render(); return `${plural(imported, "term")} imported.`; }, field("File with the columns source, target, forbidden and note", file)), list];
}

// Memory. While a person types, only similar text is looked up; similar meaning follows after a pause.
async function memory(p) {
  const base = `/projects/${p.id}`, search = el("input", { type: "search", maxLength: 2000 }), file = el("input", { type: "file", accept: ".tmx,.xml", required: true }), results = el("div");
  const remove = (id) => action("Delete", (e) => busy(e.target, "Deleting…", async () => { await api(`${base}/memory/${id}`, "DELETE"); await render(); }));
  const all = await pages(`${base}/memory`, ["Source", "Translation", "Added by", ""], (m) => [m.source, m.target, m.created_by, remove(m.id)], "Empty. Approved sentences are stored here, or import a TMX file.");
  let timer = 0, asked = 0;
  const look = async (meaning, tries = 8) => {
    const q = search.value.trim(), mine = ++asked;
    clearTimeout(timer);
    results.hidden = !q; all.hidden = Boolean(q);
    if (!q) return;
    try {
      const found = await api(`${base}/memory/search?${new URLSearchParams({ q, meaning })}`);
      if (mine !== asked) return;
      const rows = [...found.matches.map((m) => [m.source, m.target, `${m.score}% same text${m.adapted ? ", numbers updated" : ""}`, remove(m.id)]), ...found.similar.map((m) => [m.source, m.target, "similar meaning", remove(m.id)])];
      const wait = found.meaning === "pending" && tries > 0;
      results.replaceChildren(rows.length ? table(["Source", "Translation", "Match", ""], rows) : soft(wait || !meaning ? "No similar text. Looking for similar meaning…" : "Nothing close enough."), found.meaning === "not_english" ? soft("Search by meaning works only when the source language is English.") : "");
      if (!meaning) timer = setTimeout(() => look(true), 700);
      else if (wait) timer = setTimeout(() => look(true, tries - 1), POLL_MS);
    } catch (e) { if (mine === asked) failed(e); }
  };
  search.oninput = () => { asked++; clearTimeout(timer); timer = setTimeout(() => look(false), 180); };
  const last = { working: "Importing the TMX file…", ready: `The last import added ${plural(p.import_result.imported, "entry", "entries")}${p.import_result.skipped ? ` and left out ${p.import_result.skipped} that were too long` : ""}.`, failed: `The last import failed: ${p.import_error}` }[p.import_status];
  if (p.import_status === "working") again();
  return [el("h1", { textContent: "Translation memory" }), soft("Every approved sentence is stored here and offered again."), el("div", { className: "tools" }, field("Find similar text or meaning", search, "grow")),
    form("tools", "Import TMX", async () => { await api(`${base}/tmx`, "POST", { text: await read(file) }); await render(); }, field("TMX file from another tool", file)), last && note(last),
    el("div", { className: "row" }, action("Download as TMX", (e) => busy(e.target, "Preparing…", async () => {
      const response = await fetch(`/api/v1/glossary-translation-studio${base}/tmx`);
      if (!response.ok) throw new Error("The memory could not be downloaded. Try again.");
      download("memory.tmx", await response.text());
    }))), results, all];
}

// Quality
async function quality(p) {
  const base = `/projects/${p.id}/figures`;
  let figures = await api(base);
  if (figures.status === "none") figures = await api(base, "POST").catch(() => api(base));
  if (figures.status === "working") again();
  const f = figures.result, percent = (v) => (v === null ? "No data" : `${v}%`);
  const figure = (value, text) => el("div", {}, el("b", { textContent: value }), text);
  const list = (title, items, none) => [el("h3", { textContent: title }), ...(items.length ? items : [soft(none)])];
  const head = [el("h1", { textContent: "Quality" }), figures.status === "working" && note("Working out the figures. This takes a few seconds."), figures.error && note(figures.error),
    el("div", { className: "row" }, action("Work out again", (e) => busy(e.target, "Starting…", async () => { await api(base, "POST"); await render(); })), figures.updated_at && el("small", { textContent: `As of ${new Date(figures.updated_at).toLocaleString()}` }))];
  const end = [el("h3", { textContent: "Project" }), action("Delete this project", (e) => { if (confirm(`Delete “${p.name}” with its glossary, memory and documents? This cannot be undone.`)) busy(e.target, "Deleting…", async () => { await api(`/projects/${p.id}`, "DELETE"); location.hash = "#projects"; }); })];
  if (!f) return [...head, ...end];
  return [...head, el("div", { className: "figures" }, figure(percent(f.approved_percent), "of segments approved"), figure(percent(f.term_accuracy_percent), "of glossary terms used correctly"), figure(percent(f.memory_reuse_percent), "of translated words came from the memory")),
    el("progress", { max: Math.max(f.segments, 1), value: f.status.approved, ariaLabel: "Approved segments" }), soft(Object.entries(STATES).map(([state, name]) => `${name}: ${f.status[state].toLocaleString()}`).join(", ")),
    ...list("Terms that go wrong", f.weak_terms.map((t) => el("p", { textContent: `${t.term}: correct ${t.correct} of ${t.expected} times` })), "None found."),
    ...list(`Same source, different translations${f.inconsistent_total > f.inconsistent.length ? ` (first ${f.inconsistent.length} of ${f.inconsistent_total})` : ""}`, f.inconsistent.map((i) => el("div", {}, el("p", { textContent: i.source }), el("ul", {}, ...i.targets.map((textContent) => el("li", { textContent }))))), "None found."),
    ...list("How much of each suggestion survived the review", Object.entries(f.suggestion_kept_percent).map(([origin, v]) => el("p", { textContent: `${ORIGINS[origin] ?? origin}: ${v}% of the wording kept` })), "Appears after suggested segments are approved."),
    ...list("Open problems", Object.entries(f.issues).map(([rule, n]) => el("p", { textContent: `${rule}: ${n}` })), "None found."), ...end];
}

// Moving between views
function again() { const mine = visit; setTimeout(() => { if (mine === visit) render().catch(failed); }, POLL_MS); }
function navigation(current) {
  $("nav").hidden = !project;
  if (project) $("nav").replaceChildren(...Object.keys(VIEWS).map((view) => { const a = link(`#project/${project.id}/${view}`, view[0].toUpperCase() + view.slice(1)); if (view === current) a.setAttribute("aria-current", "page"); return a; }));
}
const trail = () => el("p", { className: "trail" }, link("#projects", "Projects"), ` / ${project.name} (${project.source_lang} to ${project.target_lang})`);
async function render() {
  const mine = ++visit, [kind, id, view] = location.hash.slice(1).split("/");
  const here = () => mine === visit;
  if (kind === "document" && id) {
    const doc = await api(`/documents/${id}`);
    project = await api(`/projects/${doc.project_id}`);
    if (!here()) return;
    navigation("documents");
    await openDocument(doc, trail(), me, here);
  } else if (kind === "project" && VIEWS[view]) {
    project = await api(`/projects/${id}`);
    const parts = await VIEWS[view](project);
    if (!here()) return;
    navigation(view); show(trail(), ...parts);
  } else {
    project = null;
    const parts = await projects();
    if (here()) { navigation(); show(...parts); }
  }
}
let me = null;
async function go() {
  say("Loading…");
  try { await render(); say(""); } catch (e) { failed(e); }
}
addEventListener("hashchange", go);
showUser().then((user) => { me = user; return go(); }, failed);
