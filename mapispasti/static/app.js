"use strict";

// ---------- small helpers
const $ = (id) => document.getElementById(id);

/** Build an element. Text is always set with textContent (never innerHTML),
 *  so nothing from the chat can inject HTML or scripts into the page. */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === "") continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function show(id, on = true) { $(id).hidden = !on; }
function showError(msg) { $("error").textContent = msg; show("error", !!msg); }

const pad = (n) => String(n).padStart(2, "0");
function parseISODate(s) { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d); }
function isoDate(d) { return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`; }
function shortDate(iso) { const d = parseISODate(iso); return `${d.getDate()}.${d.getMonth() + 1}`; }
function fullDate(iso) { const d = parseISODate(iso); return `${d.getDate()}.${d.getMonth() + 1}.${d.getFullYear()}`; }
function stamp(isoDateTime) {               // "2026-12-03T16:45" -> "03.12.2026 16:45"
  const [d, t] = isoDateTime.split("T");
  const [y, m, day] = d.split("-");
  return `${day}.${m}.${y} ${t.slice(0, 5)}`;
}
const todayISO = () => isoDate(new Date());

async function api(path, body, isJson = true) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": isJson ? "application/json" : "application/octet-stream" },
    body: isJson ? JSON.stringify(body) : body,
  });
  let data = null;
  try { data = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) throw new Error((data && data.error) || `שגיאה (${res.status})`);
  return data;
}

// ---------- state
let chat = null;   // {chat_id, senders, first_date, last_date, message_count, format}

// ---------- step 1: upload
const drop = $("drop");
const fileInput = $("file");

drop.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") { e.preventDefault(); fileInput.click(); }
});
fileInput.addEventListener("change", () => { if (fileInput.files[0]) handleFile(fileInput.files[0]); });
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => {
  e.preventDefault(); drop.classList.add("over");
}));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => {
  e.preventDefault(); drop.classList.remove("over");
}));
drop.addEventListener("drop", (e) => {
  const f = e.dataTransfer.files[0];
  if (f) handleFile(f);
});
// Dropping a file anywhere else on the page should not navigate away from it.
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());

async function handleFile(file) {
  showError("");
  try {
    chat = await api("/api/upload", await file.arrayBuffer(), false);
  } catch (err) {
    showError(err.message);
    fileInput.value = "";
    return;
  }
  $("file-name").textContent = file.name;
  const fmt = chat.format === "ios" ? "אייפון" : "אנדרואיד";
  $("file-stats").textContent =
    `${chat.message_count} הודעות · ${fullDate(chat.first_date)} עד ${fullDate(chat.last_date)} · ייצוא ${fmt}`;

  const me = $("me");
  me.replaceChildren(...chat.senders.map((s) => el("option", { value: s, dir: "auto" }, s)));
  const remembered = localStorage.getItem("mapispasti.me");
  if (remembered && chat.senders.includes(remembered)) me.value = remembered;

  const since = $("since");
  since.min = chat.first_date;
  since.max = chat.last_date;
  setSinceDays(7);

  show("step-upload", false);
  show("step-options");
  show("summary", false);
  me.focus();
}

// ---------- step 2: options
const WEEKDAYS = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"];
function updateSinceLabel() {
  const v = $("since").value;
  $("since-label").textContent = v ? `יום ${WEEKDAYS[parseISODate(v).getDay()]} ${fullDate(v)}` : "";
}
$("since").addEventListener("input", updateSinceLabel);

function setSinceDays(days) {
  const since = $("since");
  if (days === "all") { since.value = chat.first_date; updateSinceLabel(); return; }
  const d = parseISODate(chat.last_date);
  d.setDate(d.getDate() - Number(days));
  const v = isoDate(d);
  since.value = v < chat.first_date ? chat.first_date : v;
  updateSinceLabel();
}
document.querySelectorAll(".quick button").forEach((b) =>
  b.addEventListener("click", () => setSinceDays(b.dataset.days)));

$("change-file").addEventListener("click", resetToUpload);
$("again").addEventListener("click", () => {
  show("summary", false);
  if (chat) show("step-options"); else resetToUpload();
  window.scrollTo({ top: 0, behavior: "smooth" });
});

function resetToUpload() {
  chat = null;
  fileInput.value = "";
  showError("");
  show("step-options", false);
  show("summary", false);
  show("step-upload");
}

$("options").addEventListener("submit", async (e) => {
  e.preventDefault();
  showError("");
  const me = $("me").value;
  const since = $("since").value || null;
  localStorage.setItem("mapispasti.me", me);

  show("step-options", false);
  show("step-loading");
  const started = Date.now();
  const timer = setInterval(() => {
    $("elapsed").textContent = Math.round((Date.now() - started) / 1000);
  }, 1000);
  $("elapsed").textContent = "0";
  try {
    const summary = await api("/api/summarize", { chat_id: chat.chat_id, me, since });
    renderSummary(summary);
  } catch (err) {
    showError(err.message);
    show("step-options");
  } finally {
    clearInterval(timer);
    show("step-loading", false);
  }
});

// ---------- step 3: summary
const TYPE_LABEL = { bring: "להביא", pay: "לשלם", approve: "לאשר", other: "לעשות" };

function whenBox(date, weekday, time) {
  if (!date) return el("div", { class: "when none" }, "ללא תאריך");
  return el("div", { class: "when" },
    el("span", { class: "d" }, shortDate(date)),
    weekday ? el("span", { class: "w" }, weekday) : null,
    time ? el("span", { class: "t" }, time) : null);
}

function sources(item) {
  const box = el("details", { class: "src" },
    el("summary", {}, item.sources.length > 1 ? `הצג ${item.sources.length} הודעות מקוריות` : "הצג הודעה מקורית"));
  for (const s of item.sources) {
    let text = s.text;
    if (s.kind === "media") text = `[מדיה] ${text}`;
    if (s.kind === "deleted") text = "[הודעה נמחקה]";
    box.append(el("div", { class: "quote" },
      el("bdi", { class: "who" }, s.sender || "הודעת מערכת"),
      el("span", { class: "ts" }, `#${s.id} · ${stamp(s.timestamp)}${s.edited ? " · נערכה" : ""}`),
      el("div", { class: "txt" }, text)));
  }
  return box;
}

function unverifiedChip(item) {
  return item.unverified ? el("span", { class: "chip warn", title: "לא נמצאה הודעה מקורית. כדאי לבדוק בצ'אט." }, "לא אומת") : null;
}

function renderEvent(e) {
  const past = e.date && e.date < todayISO();
  const meta = [e.location, e.details].filter(Boolean).join(" · ");
  return el("li", { class: `item${past ? " is-past" : ""}` },
    el("div", { class: "item-row" },
      whenBox(e.date, e.date_weekday, e.time),
      el("div", { class: "body" },
        el("div", { class: "title" }, past ? el("span", { class: "chip past" }, "עבר") : null, unverifiedChip(e), e.title),
        meta ? el("div", { class: "meta" }, meta) : null,
        e.date_note ? el("div", { class: "note" }, `🧮 ${e.date_note}`) : null,
        sources(e))));
}

function renderAction(a) {
  const past = a.deadline_date && a.deadline_date < todayISO();
  const due = a.deadline_date
    ? `עד ${a.deadline_date_weekday || ""} ${fullDate(a.deadline_date)}${a.deadline_time ? ` בשעה ${a.deadline_time}` : ""}`
    : (a.deadline_expression ? `מועד: "${a.deadline_expression}"` : "ללא מועד");
  return el("li", { class: `item${past ? " is-past" : ""}` },
    el("div", { class: "item-row" },
      whenBox(a.deadline_date, a.deadline_date_weekday, a.deadline_time),
      el("div", { class: "body" },
        el("div", { class: "title" },
          el("span", { class: "chip" }, TYPE_LABEL[a.type] || "לעשות"),
          past ? el("span", { class: "chip past" }, "המועד עבר") : null,
          unverifiedChip(a),
          a.what),
        el("div", { class: "meta" }, [due, a.related_event ? `· ${a.related_event}` : ""].join(" ")),
        a.status_hint ? el("div", { class: "status" }, `👤 ${a.status_hint}`) : null,
        a.date_note ? el("div", { class: "note" }, `🧮 ${a.date_note}`) : null,
        sources(a))));
}

function renderQuestion(q) {
  const first = q.sources[0];
  return el("li", { class: "item" },
    el("div", { class: "body" },
      el("div", { class: "title" }, unverifiedChip(q), q.question),
      el("div", { class: "meta" }, "שאל/ה: ", el("bdi", {}, q.asked_by), first ? ` · ${stamp(first.timestamp)}` : ""),
      q.note ? el("div", { class: "note" }, `ℹ️ ${q.note}`) : null,
      sources(q)));
}

function renderDecision(d) {
  return el("li", { class: "item" },
    el("div", { class: "body" },
      el("div", { class: "title" }, unverifiedChip(d), d.decision),
      d.decided_by ? el("div", { class: "meta" }, "סוכם על ידי: ", el("bdi", {}, d.decided_by)) : null,
      sources(d)));
}

function fill(listId, countId, items, render, emptyText) {
  $(countId).textContent = items.length;
  $(listId).replaceChildren(...(items.length
    ? items.map(render)
    : [el("li", { class: "empty" }, emptyText)]));
}

function renderSummary(s) {
  lastSummary = s;
  show("cal-panel", false);
  const m = s.meta;
  $("summary-title").textContent = m.since ? `מה פספסת מאז ${fullDate(m.since)}` : "מה פספסת בצ'אט";
  $("summary-sub").replaceChildren("בשביל ", el("bdi", {}, m.me), ` · ${m.message_count} הודעות מ-${stamp(m.first_message)} עד ${stamp(m.last_message)}`);

  fill("list-events", "count-events", s.events, renderEvent, "אין אירועים בתקופה הזו.");
  fill("list-actions", "count-actions", s.action_items, renderAction, "אין משימות. 🎉");
  fill("list-questions", "count-questions", s.open_questions, renderQuestion, "אין שאלות שמחכות לך.");
  fill("list-decisions", "count-decisions", s.decisions, renderDecision, "לא התקבלו החלטות.");

  const engine = m.engine === "api" ? "Claude API" : "Claude Code (המנוי)";
  $("summary-foot").textContent =
    `סוכם על ידי ${m.model} דרך ${engine}. כדאי לוודא פרטים חשובים מול ההודעות המקוריות.`;
  show("summary");
  $("summary").scrollIntoView({ behavior: "smooth", block: "start" });
}

// ---------- step 4: calendar export (.ics)
let lastSummary = null;

function sourceText(item) {
  return item.sources.map((s) => `${s.sender || "הודעת מערכת"} (${stamp(s.timestamp)}): ${s.text}`).join("\n\n");
}

/** Everything with a date, as calendar entries. */
function calendarEntries(s) {
  const out = [];
  for (const e of s.events) {
    if (!e.date) continue;
    out.push({
      title: e.title, date: e.date, time: e.time, location: e.location,
      description: [e.details, e.date_note && `חישוב התאריך: ${e.date_note}`, "מתוך הצ'אט:", sourceText(e)]
        .filter(Boolean).join("\n"),
    });
  }
  for (const a of s.action_items) {
    if (!a.deadline_date) continue;
    out.push({
      title: `⏰ ${TYPE_LABEL[a.type] || "לעשות"}: ${a.what}`, date: a.deadline_date, time: a.deadline_time,
      location: null,
      description: [a.deadline_expression && `מועד: ${a.deadline_expression}`, a.status_hint,
        a.date_note && `חישוב התאריך: ${a.date_note}`, "מתוך הצ'אט:", sourceText(a)].filter(Boolean).join("\n"),
    });
  }
  return out.sort((x, y) => (x.date + (x.time || "")).localeCompare(y.date + (y.time || "")));
}

function openCalendar() {
  const entries = calendarEntries(lastSummary);
  const list = $("cal-list");
  $("cal-msg").textContent = "";
  if (!entries.length) {
    list.replaceChildren(el("li", { class: "empty" }, "אין בסיכום פריטים עם תאריך."));
    $("cal-download").disabled = true;
  } else {
    $("cal-download").disabled = false;
    list.replaceChildren(...entries.map((en, i) => {
      const past = en.date < todayISO();
      const box = el("input", { type: "checkbox", "data-i": i });
      box.checked = !past;
      return el("li", {},
        el("label", { class: past ? "past" : null }, box,
          el("span", { class: "cal-when" }, `${fullDate(en.date)}${en.time ? ` ${en.time}` : ""}`),
          el("span", {}, en.title, past ? " (עבר)" : "")));
    }));
  }
  list.entries = entries;
  show("cal-panel");
  $("cal-panel").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function downloadCalendar() {
  const list = $("cal-list");
  const items = [...list.querySelectorAll("input[type=checkbox]:checked")].map((b) => list.entries[Number(b.dataset.i)]);
  if (!items.length) { $("cal-msg").textContent = "לא סומן אף פריט."; return; }
  try {
    const res = await fetch("/api/ics", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items }),
    });
    if (!res.ok) throw new Error(((await res.json().catch(() => null)) || {}).error || `שגיאה (${res.status})`);
    const url = URL.createObjectURL(await res.blob());
    const a = el("a", { href: url, download: "ma-pispasti.ics" });
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    $("cal-msg").textContent = `ירד קובץ עם ${items.length} פריטים. פתחו אותו כדי להוסיף ליומן.`;
  } catch (err) {
    $("cal-msg").textContent = err.message;
  }
}

$("cal-open").addEventListener("click", openCalendar);
$("cal-close").addEventListener("click", () => show("cal-panel", false));
$("cal-download").addEventListener("click", downloadCalendar);

// ---------- print: open all sources first
$("print").addEventListener("click", () => window.print());
window.addEventListener("beforeprint", () => {
  document.querySelectorAll("details.src").forEach((d) => { d.dataset.wasOpen = d.open; d.open = true; });
});
window.addEventListener("afterprint", () => {
  document.querySelectorAll("details.src").forEach((d) => { d.open = d.dataset.wasOpen === "true"; });
});
