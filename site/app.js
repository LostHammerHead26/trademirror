/* ---------- Helpers ---------- */
const FLAG = { overtrading: "Over trade limit", revenge: "Soon after a loss", held_into_expiry: "Held into expiry", after_loss_limit: "Past loss limit", expiry_day: "Expiry-day trade", averaging_down: "Averaged down", oversized: "Oversized", held_loser: "Loser held long" };
const units = p => { const [one, many] = p.unit || ["trade", "trades"]; return `${p.count} ${p.count === 1 ? one : many}`; };   // some habits count adds or entries, not trades
/* Habits already seen on something still open. There is no result until it closes. */
const openHabits = list => { const f = [...new Set(list.flatMap(t => t.flags))].filter(k => k === "averaging_down" || k === "oversized"); return f.length ? `<span class="badges" style="margin:4px 0">${f.map(k => `<span class="badge flag">${FLAG[k]}</span>`).join("")}<span class="note">No result until it closes</span></span>` : ""; };
const openHabitsOf = key => openHabits(report.open_entries.filter(t => t.key === key));
const CONF = { strong: "Strong evidence", leaning: "Leaning, not proven", early: "Too early to judge" };
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])).replace(/([+−])₹/g, "$1\u2060₹"); // keeps "+₹775" on one line
const inr = (x, sign = true, rs = "₹") => {
  if (x === null || x === undefined) return "–";
  const n = Math.round(Math.abs(x)), s = rs + n.toLocaleString("en-IN");
  return (!n ? s : x < 0 ? "−" + s : (sign ? "+" : "") + s).replace(/^([+−])/, "$1\u2060");   // the sign never wraps away from its amount
};
const price = x => x === null || x === undefined ? "–" : "₹" + Number(x).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const cls = x => Math.round(x) > 0 ? "pos" : Math.round(x) < 0 ? "neg" : "";
const pct = x => x === null || x === undefined ? "–" : x + "%";
const plural = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const D = s => new Date(s.slice(0, 10) + "T00:00:00");
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fmt = (s, o) => D(s).toLocaleDateString("en-IN", o);
const fmtDate = s => fmt(s, { weekday: "short", day: "numeric", month: "short" });
const fmtLong = s => fmt(s, { weekday: "long", day: "numeric", month: "long" });
const fmtTime = s => s.slice(11, 16);
const held = t => t.expired ? "Expired" : t.out_date !== t.in_date ? plural(Math.round((D(t.out_date) - D(t.in_date)) / 864e5), "day") : !t.time_known ? "Same day" : t.minutes_held < 1 ? "Under 1 min" : t.minutes_held < 60 ? Math.round(t.minutes_held) + " min" : `${Math.floor(Math.round(t.minutes_held) / 60)} h ${Math.round(t.minutes_held) % 60} min`;
const moodTag = t => t.mood && report.moods ? `<span class="mood-tag">${esc(report.moods[t.mood])}</span>` : "";
const oddTime = t => (report.insights && report.insights.odd_times || []).filter(o => o.id === t.id);
const fmtR = r => r === null || r === undefined ? "–" : `${r > 0 ? "+" : r < 0 ? "−" : ""}${Math.abs(r).toFixed(2)}R`;
const flags = t => oddTime(t).map(o => `<span class="badge flag" title="Your broker's file records the ${o.when} at ${fmtTime(o.time)}">${o.when === "entry" ? "Entry" : "Exit"} after 15:30</span>`).join("") + t.flags.map(f => `<span class="badge ${f === "expiry_day" && !report.settings.no_expiry ? "" : "flag"}">${FLAG[f] || esc(f)}</span>`).join("");

let report = null, month = null, week = null, chartView = "total";
const blank = () => ({ ids: null, idsTitle: "", text: "", result: "", flag: "", month: "", mood: "", setup: "" });
const picked = new Set();   // note keys of trades selected for bulk tagging
let filter = blank(), sort = { key: "entry", dir: -1 };

/* Requests go to a background worker in this browser (worker.js), never to a server. */
const engine = new Worker("worker.js?v=11", { type: "module" }), waiting = new Map();
let engineFailed = false, nextId = 1;
const START_ERROR = "The app couldn't start. Check your internet connection and reload the page. It needs an up-to-date Chrome, Edge, Firefox or Safari.";
function failEngine() {
  engineFailed = true;
  for (const done of waiting.values()) done({ ok: false, data: { error: START_ERROR } });
  waiting.clear();
}
engine.onerror = failEngine;
engine.onmessage = ({ data: m }) => {
  if (m.ready) return;
  if (m.failed) return failEngine();
  const done = waiting.get(m.id); waiting.delete(m.id);
  if (done) done({ ok: m.ok, data: JSON.parse(m.text) });
};
function ask(path, body, name) {
  if (engineFailed) return Promise.resolve({ ok: false, data: { error: START_ERROR } });
  return new Promise(done => {
    const id = nextId++, bytes = typeof body === "string" ? new TextEncoder().encode(body).buffer : body || null;
    waiting.set(id, done); engine.postMessage({ id, path, body: bytes, name });
  });
}
async function api(path, body, name) {
  const { ok, data } = await ask(path, body, name);
  $("error").hidden = !!ok;
  if (!ok) { $("error").textContent = data.error || "That didn't work. Try again."; document.querySelectorAll("dialog[open]").forEach(d => d.close()); window.scrollTo(0, 0); return null; }
  return data;
}
const post = (path, body) => api(path, JSON.stringify(body || {}));
const load = async () => { const r = await api("/api/report"); if (r) render(r); return r; };
function toast(msg) { const t = $("toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(toast.timer); toast.timer = setTimeout(() => t.classList.remove("show"), 3800); }

/* ---------- Render ---------- */
function render(r) {
  const fresh = !report || report.source !== r.source || report.summary.last_date !== r.summary.last_date;
  report = r;
  const s = r.summary;
  if (fresh) { month = (s.last_date || iso(new Date())).slice(0, 7); week = r.weekly.length ? r.weekly[r.weekly.length - 1].week_start : null; }
  const y = { day: "numeric", month: "short", year: "numeric" };
  $("range").textContent = [
    r.source === "sample" ? "Made-up sample trades, shown until you add your own file." : "",
    s.first_date ? `${fmt(s.first_date, y)} to ${fmt(s.last_date, y)}, ${plural(s.trades, "trade")}.` : "No trades in this data yet.",
    s.trades_without_time ? `${plural(s.trades_without_time, "older trade")} have no times, so time-based checks skip them.` : "",
    r.skipped_rows ? `${plural(r.skipped_rows, "row")} in the file couldn't be read.` : "",
  ].filter(Boolean).join(" ");
  $("footNote").textContent = "P&L is after charges. Each day's charges are shared among that day's trades by turnover. A partial exit counts as its own trade. Unsold options past expiry are counted as expiring worthless. Describes your past trades only; not investment advice.";
  renderFiles(r);
  renderOverview(r); renderCalendar(); renderPatterns(r); renderResults(r.insights); renderSetups(r); renderPlaybook(r); renderStrategies(r); renderCombos(r.combos); renderDrawdown(r.insights && r.insights.drawdown); renderCommitment(r); renderSim(r); renderTagOlder(r); renderAudit(r.audit, r.rules);
  renderTradeFilters(); renderTrades(); renderTradeTables(r); renderSettings(r);
}

function renderOverview(r) {
  const s = r.summary, d = r.discipline;
  const src = { ledger: "exact, from your ledger", calculated: "worked out from your broker's rates",
    mixed: `exact from your ledger except ${plural(s.estimated_charge_days, "day")} worked out from your broker's rates`, estimate: "estimated" }[s.charges_source] || "";
  setNum($("netPnl"), s.pnl, "inr"); $("netPnl").className = "hero-num " + cls(s.pnl);
  const heroCard = $("netPnl").closest(".card"); heroCard.classList.toggle("up", s.pnl > 0); heroCard.classList.toggle("down", s.pnl < 0);
  $("netHint").textContent = `${inr(s.gross)} before ${inr(s.total_charges, false)} in charges`;
  $("chargeSplit").textContent = [src ? `Charges are ${src}.` : "", chargeLine(s.charges_detail)].filter(Boolean).join(" ");
  setNum($("score"), d.score, "int");
  $("ringBox").setAttribute("aria-label", `Discipline score ${d.score} out of 100, level ${d.level ? d.level.name : ""}`);
  setRing(d.score);
  if (d.level) {
    $("levelName").textContent = d.level.name;
    $("ladder").innerHTML = d.level.levels.map((n, i) => `<i class="${i <= d.level.index ? "on" : ""}" title="${esc(n)}"></i>`).join("");
    $("levelNext").textContent = d.level.next ? `${plural(d.level.points_to_next, "point")} to ${d.level.next}` : "Top level";
  }
  $("streak").hidden = false;
  $("streakText").textContent = d.current_streak ? `${d.current_streak}-day clean streak · best ${d.best_streak}` : `Best clean streak: ${plural(d.best_streak, "day")}`;
  renderMilestones(r.milestones || []);
  const last = r.days.slice(-20);
  $("dayboxes").innerHTML = last.map(x => `<button class="${x.clean ? "" : "broke"}" data-day="${x.date}" title="${fmtDate(x.date)}: ${x.clean ? "kept every rule" : "broke a rule"}" aria-label="${fmtDate(x.date)}: ${x.clean ? "kept every rule" : "broke a rule"}"></button>`).join("");
  $("dayboxNote").textContent = last.length ? `Last ${plural(last.length, "trading day")}. Filled means you kept every rule.` : "";
  $("planFacts").innerHTML = [["Days that kept every rule", `${d.clean_days} of ${d.total_days}`], ["Trades that kept every rule", `${d.clean_trades} of ${d.total_trades}`]]
    .map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join("");
  renderAction(r); renderHabit(r); $("cardLink").hidden = !r.months.length;
  $("stats").innerHTML = [["Win rate", s.win_rate, `${s.wins} of ${plural(s.trades, "trade")}`, "", "pct"], ["Average win", s.avg_win, "per winning trade", "pos", "inr"], ["Average loss", s.avg_loss, "per losing trade", "neg", "inr"],
    ["Average trade", s.avg_pnl, "after charges", cls(s.avg_pnl), "inr"], ["Profit and loss days", `${s.green_days} / ${s.red_days}`, "up days / down days"]]
    .map(([l, v, h, c, f]) => `<div><div class="note">${l}</div><div class="v ${c || ""}" ${f && v !== null && v !== undefined ? `data-n="${v}" data-f="${f}"` : ""}>${f ? fmtNum(v, f) : v}</div><div class="note">${h}</div></div>`).join("");
  animateNumbers($("stats"), true);
  const key = [r.source, s.trades, s.pnl, chartView].join("|");
  renderChart(key !== renderOverview.key); renderOverview.key = key;
}

/* The Overview's two side cards: one thing to do, one habit to fix. */
const STEP_BTN = { day: `data-review=""`, tag: `data-tag-open="recent"`, add: `data-step="add"`, review: `data-go="commitSec"`, choose: `data-go="commitSec"` };
function renderAction(r) {
  const [now, then] = r.next_steps, A = r.source !== "sample" && r.commitments && r.commitments.active;
  const [c, l] = A ? COMMIT_BADGE[A.status] || ["", A.status] : [];
  $("actionCard").innerHTML = `<h2 class="kicker">One thing to do</h2>` + (now
    ? `<h3>${esc(now.title)}</h3><p class="note">${esc(now.text)}</p><button class="btn" ${STEP_BTN[now.id]}>${esc(now.button)}</button>`
    : `<h3>You're up to date</h3><p class="note">After the market closes, add the day's files to review it.</p><button class="btn ghost" data-review="files">Add today's files</button>`)
    + (then ? `<p class="note foot">Then: <button class="linkbtn" ${STEP_BTN[then.id]}>${esc(then.title)}</button></p>` : "")
    + (A ? `<div class="foot"><p class="note">${A.status === "upcoming" ? "Next week's" : "This week's"} commitment: ${esc(A.text)}.</p><div class="btns" style="margin-top:8px;align-items:center"><span class="badge ${c}">${l}</span><button class="linkbtn" data-go="commitSec">Details</button></div></div>` : "");
}
function renderHabit(r) {
  const p = r.patterns.find(x => x.key === r.habit), foot = `<p class="foot"><a class="linkbtn" href="#habitsTab">See every habit</a></p>`;
  $("habitCard").innerHTML = p
    ? `<h2 class="kicker">One habit to ${p.conf === "strong" ? "fix" : "watch"}</h2><h3>${esc(p.title)}</h3><span class="amount-l ${cls(p.pnl)}">${inr(p.pnl)}</span>
       <p class="note">${p.label ? `${esc(p.label)}${p.estimate ? ", an estimate" : ""}. ` : ""}From ${units(p)}. Won ${pct(p.win_rate)}, against ${pct(p.others_win_rate)} on your others.${p.driven ? ` Mostly one ${(p.unit || ["trade"])[0]}: without it, ${inr(p.without_top)}.` : ""}</p>
       <span class="badge ${p.conf === "strong" ? "strong" : "flag"}">${CONF[p.conf]}</span><button class="btn ghost" data-pattern="${p.key}">See these trades</button>${foot}`
    : `<h2 class="kicker">One habit to fix</h2><h3>None yet</h3><p class="note">${esc(r.headline || "None of the habits this app checks has lost you money.")}</p>${foot}`;
}

const COMMIT_BADGE = { kept_so_far: ["good", "Kept so far"], kept: ["good", "Kept"], broken: ["flag", "Broken"], no_trades: ["", "No trades yet"],
  not_tested: ["", "Not tested"], not_tested_yet: ["", "Not tested yet"], upcoming: ["strong", "Starts Monday"] };
const PARAM_UI = {
  expiry_window: p => `<label>From<input type="time" class="field" data-cp="from" value="${p.from}"></label><label>To<input type="time" class="field" data-cp="to" value="${p.to}"></label>`,
  max_trades: p => `<label>Trades a day<span class="unit"><input type="number" min="1" max="50" data-cp="max" value="${p.max}"></span></label>`,
  no_before: p => `<label>Time<input type="time" class="field" data-cp="time" value="${p.time}"></label>`,
  no_after: p => `<label>Time<input type="time" class="field" data-cp="time" value="${p.time}"></label>`,
  cool_off: p => `<label>Wait<span class="unit"><input type="number" min="1" max="240" data-cp="minutes" value="${p.minutes}"> min</span></label>`,
  daily_stop: p => `<label>Daily loss<span class="unit">₹ <input type="number" min="1" step="any" data-cp="amount" value="${p.amount}"></span></label>`,
};
let commitWeek = "next";
function weekRange(mon) { const d = D(mon); const f = new Date(d); f.setDate(d.getDate() + 4); return `${fmt(mon, { day: "numeric", month: "short" })} to ${f.toLocaleDateString("en-IN", { day: "numeric", month: "short" })}`; }
function showCommitForm(kind, params, note, cancellable) {
  const C = report.commitments, T = C.templates;
  $("cKind").innerHTML = Object.entries(T).map(([k, v]) => `<option value="${k}">${esc(v.title)}</option>`).join("");
  $("cKind").value = kind || "expiry_window";
  const draw = p => { $("cParams").innerHTML = PARAM_UI[$("cKind").value]({ ...T[$("cKind").value].params, ...(p || {}) }); };
  draw(params); $("cKind").onchange = () => draw();
  commitWeek = C.weeks.current ? "current" : "next";
  document.querySelectorAll("[data-week-pick]").forEach(b => {
    const ok = !!C.weeks[b.dataset.weekPick]; b.disabled = !ok; b.title = ok ? weekRange(C.weeks[b.dataset.weekPick]) : "This week has ended";
    b.classList.toggle("on", b.dataset.weekPick === commitWeek); b.setAttribute("aria-pressed", b.dataset.weekPick === commitWeek);
  });
  $("cNote").textContent = (note ? note + " " : "") + `Only trades entered after you save it count, and it's never backdated. ${C.weeks.current ? "" : "This week has ended, so it will be for next week."}`;
  $("cCancel").hidden = !cancellable; $("commitForm").hidden = false;
}
function renderCommitment(r) {
  const C = r.commitments, body = $("commitBody"), badge = $("commitBadge"), A = C && C.active, R = C && C.review;
  $("commitForm").hidden = true;
  if (r.source === "sample") {
    $("commitTitle").textContent = "One commitment a week"; badge.innerHTML = ""; $("commitHistory").hidden = true; $("commitSub").hidden = false;
    body.innerHTML = `<p class="note mt-1">Commitments are judged on your own trades. Add your tradebook to choose one.</p>`; return;
  }
  $("commitSub").hidden = !!(A || R);
  const brokeList = j => j.breaking_ids.length ? `<h3 style="margin-top:14px">Trades that broke it</h3>${tradeList(r.trades.filter(t => j.breaking_ids.includes(t.id)))}` : "";
  const status = j => { const [c, l] = COMMIT_BADGE[j.status] || ["", j.status]; return `<span class="badge ${c}">${l}</span>`; };
  if (A) {
    $("commitTitle").textContent = A.status === "upcoming" ? "Next week's commitment" : "This week's commitment";
    badge.innerHTML = status(A);
    body.innerHTML = `<p class="commit-text">${esc(A.text)}</p>
      <p class="note">${weekRange(A.week_start)} · saved ${fmtDate(A.start)} ${fmtTime(A.start.replace("T", " "))}; only trades entered after that count.</p>
      <p class="mt-1">${esc(A.summary)}</p>${brokeList(A)}
      <div class="btns" style="margin-top:14px"><button class="btn ghost" data-commit-drop="${A.id}">Drop this commitment</button></div>`;
  } else if (R) {
    $("commitTitle").textContent = "Last week's commitment";
    badge.innerHTML = status(R);
    body.innerHTML = `<p class="commit-text">${esc(R.text)}</p><p class="note">${weekRange(R.week_start)}</p>
      <p class="mt-1">${esc(R.summary)}</p>${brokeList(R)}
      <div class="btns" style="margin-top:14px"><button class="btn" data-commit-repeat="${R.id}">Repeat it</button><button class="btn ghost" data-commit-change="${R.id}">Change it</button><button class="btn ghost" data-commit-drop="${R.id}">Drop it</button></div>`;
  } else {
    $("commitTitle").textContent = "One commitment a week"; badge.innerHTML = "";
    body.innerHTML = "";
    showCommitForm();
  }
  const past = (C.history || []).filter(h => !(R && h.id === R.id));
  $("commitHistory").hidden = !past.length;
  $("commitPast").innerHTML = past.map(h => `<div class="row"><span>${weekRange(h.week_start)}<br><span class="note">${esc(h.text)}</span></span><span style="text-align:right">${h.dropped ? `<span class="badge">Dropped</span>` : status(h)}${h.breaking_ids.length ? `<br><span class="note">${plural(h.breaking_ids.length, "trade")}, <span style="white-space:nowrap">${inr(h.breaking_net)}</span></span>` : ""}</span></div>`).join("");
}

/* ---------- What-if simulator ---------- */
let simLast = null, simTimer = null;
function simRules() {
  const on = k => document.querySelector(`[data-simon="${k}"]`).checked, v = k => document.querySelector(`[data-sim="${k}"]`).value;
  const r = {};
  if (on("trade_limit")) r.trade_limit = v("trade_limit");
  if (on("daily_stop")) r.daily_stop = v("daily_stop");
  if (on("cool_off")) r.cool_off = v("cool_off");
  if (on("no_expiry")) r.no_expiry = true;
  if (on("block_window")) r.block_window = { from: v("from"), to: v("to") };
  if (on("exclude_setup") && v("exclude_setup")) r.exclude_setup = v("exclude_setup");
  return r;
}
function setSimRules(r) {
  const set = (k, on, val) => { document.querySelector(`[data-simon="${k}"]`).checked = on; if (val !== undefined) document.querySelector(`[data-sim="${k}"]`).value = val; };
  set("trade_limit", "trade_limit" in r, r.trade_limit); set("daily_stop", "daily_stop" in r, r.daily_stop); set("cool_off", "cool_off" in r, r.cool_off);
  set("no_expiry", !!r.no_expiry); set("exclude_setup", "exclude_setup" in r, r.exclude_setup);
  document.querySelector('[data-simon="block_window"]').checked = !!r.block_window;
  if (r.block_window) { document.querySelector('[data-sim="from"]').value = r.block_window.from; document.querySelector('[data-sim="to"]').value = r.block_window.to; }
  runSim();
}
function runSim() { clearTimeout(simTimer); simTimer = setTimeout(async () => { const r = await post("/api/simulate", { rules: simRules() }); if (r) { simLast = r; drawSim(r); } }, 250); }
function drawSim(r) {
  const box = $("simOut");
  if (r.empty) { box.innerHTML = `<p class="finding">No trades to replay yet.</p><p class="note">${esc(r.caveat)}</p>`; return; }
  const a = r.all, A = a.actual, S = a.simulated, none = !Object.keys(r.rules).length;
  const row = (label, x, y, f, better) => `<tr><td>${label}</td><td>${f(x)}</td><td class="${x === y ? "" : better(x, y) ? "pos" : "neg"}">${f(y)}</td></tr>`;
  const rs = Object.entries(r.reasons || {}).map(([k, n]) => `${n} ${{ limit: "by the trade limit", stop: "by the loss stop", cool_off: "by the cool-off", expiry: "on expiry day", window: "in the window", setup: "by setup" }[k]}`).join(", ");
  const half = (h, label) => `<div><span class="note">${label}</span><br><span class="note">${fmt(h.from, { day: "numeric", month: "short" })} to ${fmt(h.to, { day: "numeric", month: "short" })} · ${plural(h.days, "trading day")}</span>
      <p style="margin-top:8px">${inr(h.actual.net)} → <b class="${cls(h.change)}">${inr(h.simulated.net)}</b></p><p class="note">Change ${inr(h.change)} · ${plural(h.blocked, "trade")} blocked</p></div>`;
  const v = r.split && r.split.verdict, vcls = v ? ({ held: "ok", did_not_hold: "warn", too_few: "plain", later_only: "plain", no_help: "plain" }[v.key]) : "";
  const w = r.without_biggest;
  box.innerHTML = `<div class="row-top"><h3>${none ? "Your actual trades" : "With these rules"}</h3>${none ? "" : `<span class="badge ${a.change > 0 ? "good" : a.change < 0 ? "flag" : ""}">${inr(a.change)}</span>`}</div>
    <p class="note">${esc(none ? "Switch on a rule to see which trades it would block." : r.text)}</p>
    <table class="simtable"><thead><tr><th></th><th>Actual</th><th>${none ? "Simulated" : "With rules"}</th></tr></thead><tbody>
      ${row("Net P&amp;L", A.net, S.net, x => inr(x), (x, y) => y > x)}
      ${row("Trades", A.trades, S.trades, x => x, () => true).replace(/class="(pos|neg)"/, "")}
      ${row("Win rate", A.win_rate, S.win_rate, x => x === null ? "–" : x + "%", (x, y) => y > x)}
      ${row("Largest drawdown", A.max_drawdown, S.max_drawdown, x => inr(-x), (x, y) => y < x)}
    </tbody></table>
    ${none ? "" : `${facts([["Trades blocked", `${a.blocked}${rs ? `<br><span class="note">${rs}</span>` : ""}`], ["Winners blocked", `${a.winners_blocked} · ${inr(a.winners_net)}`, a.winners_blocked ? "neg" : ""], ["Losers avoided", `${a.losers_avoided} · ${inr(a.losers_net)}`, a.losers_avoided ? "pos" : ""]])}
    ${w ? `<p class="note mt-1">Without your single biggest trade (${inr(w.trade_net)} on ${fmtDate(w.date)}): ${inr(w.actual.net)} actual, ${inr(w.simulated.net)} with these rules.</p>` : ""}
    ${r.split ? `<h3 style="margin-top:16px">Does it hold up?</h3><p class="note">Split by date, never shuffled: the earliest 70% of trading days, then the latest 30%.</p>
      <div class="halves">${half(r.split.earlier, "Earlier trades")}${half(r.split.later, "Later check")}</div>
      <div class="verdict ${vcls}">${esc(v.text)}</div>` : `<p class="note mt-1">Too few trading days to split into earlier and later.</p>`}
    <div class="btns" style="margin-top:14px">${a.blocked ? `<button type="button" class="btn ghost" id="simSeeBlocked">See blocked trades</button>` : ""}
      ${report.source === "sample" ? "" : `<input class="field" id="simName" maxlength="40" placeholder="Name (optional)" aria-label="Scenario name" style="width:160px"><button type="button" class="btn" id="simSave">Save scenario</button>`}</div>`}
    ${r.untimed ? `<p class="note mt-1">${plural(r.untimed, "trade")} without a time skip the time-based rules.</p>` : ""}
    <p class="note mt-1">${esc(r.caveat)} Each kept trade keeps its own net P&amp;L after charges; on days covered by your ledger the broker's actual total could differ by a few rupees.</p>`;
  const sb = $("simSeeBlocked"); if (sb) sb.onclick = () => showTrades({ ids: new Set(r.all.blocked_ids), idsTitle: "Trades these rules would block" });
  const sv = $("simSave"); if (sv) sv.onclick = async () => { const x = await post("/api/scenario/save", { rules: simRules(), name: $("simName").value }); if (x) { render(x); toast("Scenario saved. From now on it's tracked on new trades."); } };
}
function renderSim(r) {
  const setups = [...new Set(r.trades.map(t => t.setup).filter(Boolean))];
  const sel = $("simSetup"), cur = sel.value;
  sel.innerHTML = setups.length ? setups.map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("") : `<option value="">No setups tagged yet</option>`;
  if (setups.includes(cur)) sel.value = cur;
  sel.disabled = !setups.length; $("simSetupOn").disabled = !setups.length; if (!setups.length) $("simSetupOn").checked = false;
  const list = r.scenarios || [], box = $("simSaved");
  box.hidden = r.source === "sample";
  box.innerHTML = `<h3>Saved scenarios</h3><p class="note">The fairest test: once saved, a scenario is tracked only on trades you enter afterwards.</p>` +
    (list.length ? list.map(x => `<div class="saved-row"><span><b>${esc(x.name)}</b><br><span class="note">${esc(x.text)} · saved ${fmtDate(x.saved)}</span></span>
      <span style="text-align:right">${x.since ? `<span class="note">Since you saved this: ${plural(x.since_trades, "trade")}</span><br>${inr(x.since.actual.net)} → <b class="${cls(x.since.change)}">${inr(x.since.simulated.net)}</b> <span class="note">(${plural(x.since.blocked, "blocked trade")})</span>` : `<span class="note">No trades since you saved this yet.</span>`}
      <br><button type="button" class="linkbtn" data-sim-load="${x.id}">Load</button> · <button type="button" class="linkbtn" data-sim-del="${x.id}">Delete</button></span></div>`).join("") : `<p class="note mt-1">None yet. Set some rules above and press Save scenario.</p>`);
  runSim();
}

function renderDrawdown(dd) {
  const body = $("ddBody"), badge = $("ddBadge");
  if (!dd) { badge.innerHTML = ""; body.innerHTML = `<div style="grid-column:1/-1"><p>No trading days yet, so there's no drawdown to show.</p></div>`; return; }
  const L = dd.largest, C = dd.current, long = d => fmt(d, { weekday: "short", day: "numeric", month: "short" });
  const from = d => d ? long(d) : "the start (₹0, before your first trade)";
  if (!L) {
    badge.innerHTML = `<span class="badge good">At a new high</span>`;
    body.innerHTML = `<div style="grid-column:1/-1"><p>No fall from a peak yet: every day's closing total so far has been a new high.</p></div>`;
    return;
  }
  const inFall = report.trades.filter(t => t.out_date > (L.peak_date || "") && t.out_date <= L.low_date).map(t => t.id);
  groupLists.push({ ids: inFall, title: "Trades during your largest drawdown" });
  badge.innerHTML = C.at_peak ? `<span class="badge good">At a new high</span>` : "";
  body.innerHTML = `<div><span class="note">Largest fall</span><div class="big neg">${inr(-L.amount)}</div>
      <p>From ${inr(L.peak)} on ${from(L.peak_date)} down to ${inr(L.low)} on ${long(L.low_date)}, over ${plural(L.days_in, "trading day")}.</p>
      <p class="mt-1">${L.recovered ? `<span class="badge good">Recovered</span> back to that peak on ${long(L.recovered_date)}, ${plural(L.days_to_recover, "trading day")} after the low.` : `<span class="badge flag">Not recovered yet</span>`}</p>
      <div class="btns"><button class="btn ghost" data-group="${groupLists.length - 1}">See these trades</button></div></div>
    <div><span class="note">Now</span><div class="big ${C.at_peak ? "pos" : "neg"}">${C.at_peak ? "At a peak" : inr(-C.amount)}</div>
      <p>${C.at_peak ? `Your running total of ${inr(C.total)} is the highest so far.` : `Below your peak of ${inr(C.peak)} on ${from(C.peak_date)}; ${plural(C.days_since_peak, "trading day")} since that peak.`}</p></div>`;
}

/* ---------- Motion helpers: numbers count up, the ring fills ---------- */
const still = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const fmtNum = (v, f) => v === null || v === undefined ? "–" : f === "inr" ? inr(v) : f === "pct" ? (Math.round(v * 10) / 10) + "%" : String(Math.round(v));
function setNum(el, v, f) { el.dataset.n = v ?? ""; el.dataset.f = f; if (el._v === undefined) el.textContent = fmtNum(v, f); animateNumbers(el.parentNode, false); }
// Count every [data-n] inside `root` up to its value. fromZero replays it (used when a screen opens).
function animateNumbers(root, fromZero) {
  root.querySelectorAll("[data-n]").forEach(el => {
    const to = el.dataset.n === "" ? null : +el.dataset.n, f = el.dataset.f, from = fromZero ? 0 : (el._v ?? 0);
    cancelAnimationFrame(el._raf);
    if (to === null || still() || from === to) { el.textContent = fmtNum(to, f); el._v = to; return; }
    const t0 = performance.now(), dur = 900;
    const step = now => {
      const k = Math.min(1, (now - t0) / dur), e = 1 - Math.pow(1 - k, 3), v = from + (to - from) * e;
      el.textContent = fmtNum(f === "pct" ? Math.round(v * 10) / 10 : v, f); el._v = k < 1 ? v : to;
      if (k < 1) el._raf = requestAnimationFrame(step);
    };
    el._raf = requestAnimationFrame(step);
  });
}
function setRing(score, replay) {
  const c = $("ringVal"), off = String(1 - Math.max(0, Math.min(100, score)) / 100);
  if (replay && !still()) { c.style.transition = "none"; c.style.strokeDashoffset = "1"; c.getBoundingClientRect(); c.style.transition = ""; }
  requestAnimationFrame(() => { c.style.strokeDashoffset = off; });
}
function renderMilestones(list) {
  const msKey = "tj-ms-seen-" + (report ? report.source : "x");   // remembered separately for the sample and your own trades
  let seen = null; try { seen = JSON.parse(localStorage.getItem(msKey) || "null"); } catch (e) {}
  const got = list.filter(m => m.got).map(m => m.id), fresh = seen ? got.filter(id => !seen.includes(id)) : [];
  $("milestones").innerHTML = list.map(m => `<div class="ms ${m.got ? "got" : ""} ${fresh.includes(m.id) ? "new" : ""}">
    <div class="mi"><svg class="icon" aria-hidden="true"><use href="#${m.id.startsWith("streak") ? "i-streak" : "i-medal"}"/></svg></div>
    <b>${esc(m.name)}</b><p>${esc(m.note)}</p><div class="pbar" role="meter" aria-label="${esc(m.name)} progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(m.progress * 100)}"><i style="width:${Math.round(m.progress * 100)}%"></i></div></div>`).join("");
  $("msCount").textContent = `${got.length} of ${list.length} earned`;
  try { localStorage.setItem(msKey, JSON.stringify(got)); } catch (e) {}
  if (fresh.length) toast(`Milestone earned: ${list.find(m => m.id === fresh[0]).name}${fresh.length > 1 ? ` and ${fresh.length - 1} more` : ""}.`);
}

/* ---------- Chart ---------- */
function niceTicks(lo, hi) {
  const raw = (hi - lo || 1) / 4, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].map(m => m * p).find(x => x >= raw);
  const out = []; for (let v = Math.floor(lo / step) * step; v < hi + step * .999; v += step) out.push(Math.round(v * 100) / 100);
  return out;
}
function renderChart(anim) {
  const el = $("chart"), days = report ? report.days : [];
  el.classList.toggle("anim", !!anim && !still());
  if (!days.length) { el.innerHTML = `<div class="empty">No trading days yet. Add your tradebook to see your P&amp;L here.</div>`; return; }
  const W = el.clientWidth, H = el.clientHeight; if (!W) return;
  let run = 0; const pts = days.map(d => ({ ...d, total: (run += d.pnl) })), total = chartView === "total";
  const vals = pts.map(p => total ? p.total : p.pnl), ticks = niceTicks(Math.min(0, ...vals), Math.max(0, ...vals));
  const lo = ticks[0], hi = ticks[ticks.length - 1], big = Math.max(Math.abs(lo), Math.abs(hi)) >= 1e5;
  const lab = v => big && v ? (v < 0 ? "−" : "") + "₹" + (Math.abs(v) / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + "L" : inr(v, false);
  const L = 58, R = total ? 12 : 4, T = 16, B = 24, band = (W - L - R) / pts.length;
  const x = i => L + band * (i + .5), y = v => T + (hi - v) / (hi - lo) * (H - T - B);
  let g = ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="var(${v === 0 ? "--muted" : "--grid"})" ${v === 0 ? 'stroke-opacity=".55"' : ""}/><text x="${L - 10}" y="${y(v) + 4}" text-anchor="end">${lab(v)}</text>`).join("");
  let lastX = -99;
  pts.forEach((p, i) => { if ((!i || p.date.slice(0, 7) !== pts[i - 1].date.slice(0, 7)) && x(i) - lastX > 34) { lastX = x(i); g += `<text x="${x(i) - band / 2 + 1}" y="${H - 4}">${fmt(p.date, { month: "short" })}</text>`; } });
  const flagDot = (cx, cy, i) => `<circle class="dot" style="animation-delay:${(0.35 + 0.85 * i / pts.length).toFixed(2)}s" cx="${cx}" cy="${cy}" r="5" fill="var(--flag)" stroke="var(--surface)" stroke-width="2"/>`;
  const ddl = total && report.insights && report.insights.drawdown && report.insights.drawdown.largest;
  $("ddKey").hidden = !ddl;   // the shading only appears on the running total
  if (ddl && ddl.low_i < pts.length) {
    const x0 = ddl.peak_i >= 0 ? x(ddl.peak_i) : L, x1 = x(ddl.low_i);
    g += `<rect x="${x0}" y="${T}" width="${Math.max(2, x1 - x0)}" height="${H - T - B}" fill="var(--neg)" fill-opacity=".10" rx="4"><title>Largest drawdown: ${inr(-ddl.amount)}</title></rect>
      ${x1 - x0 >= 80 ? `<text x="${(x0 + x1) / 2}" y="${T + 12}" text-anchor="middle" style="fill:var(--neg)">${inr(-ddl.amount)}</text>` : ""}`;
  }
  if (total) {
    const path = pts.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(p.total).toFixed(1)}`).join("");
    g += `<defs><linearGradient id="areaFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--accent)" stop-opacity=".28"/><stop offset="1" stop-color="var(--accent)" stop-opacity="0"/></linearGradient></defs>
      <path class="area" d="${path}L${x(pts.length - 1)} ${y(0)}L${x(0)} ${y(0)}Z" fill="url(#areaFill)"/><path class="line" pathLength="1" d="${path}" fill="none" stroke="var(--accent)" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round"/>`;
    const e = pts.length - 1;
    g += pts.map((p, i) => p.clean ? "" : flagDot(x(i), y(p.total), i)).join("");
    if (pts[e].clean) g += `<circle class="dot" style="animation-delay:1.1s" cx="${x(e)}" cy="${y(pts[e].total)}" r="4.500" fill="var(--accent)" stroke="var(--surface)" stroke-width="2"/>`;
  } else {
    const bw = Math.max(2, Math.min(24, band - 2));
    g += pts.map((p, i) => {
      const up = p.pnl >= 0, y0 = y(0), h = Math.max(1, Math.abs(y(p.pnl) - y0)), r = Math.min(4, bw / 2, h), a = x(i) - bw / 2, b = a + bw, t = up ? y0 - h : y0 + h, k = up ? r : -r;
      return `<path class="barv ${up ? "up" : "dn"}" style="animation-delay:${(0.6 * i / pts.length).toFixed(2)}s" d="M${a} ${y0}V${t + k}Q${a} ${t} ${a + r} ${t}H${b - r}Q${b} ${t} ${b} ${t + k}V${y0}Z" fill="var(${up ? "--pos" : "--neg"})"/>` + (p.clean ? "" : flagDot(x(i), up ? t - 9 : t + 9, i));
    }).join("");
  }
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" tabindex="0" role="img" aria-label="${total ? "Running total of P&L" : "P&L for each day"}, ending at ${inr(vals[vals.length - 1])}. Use the left and right arrow keys to move between days and Enter to open one. The same figures are in Trades, By day.">${g}<line id="cross" y1="${T}" y2="${H - B}" stroke="var(--muted)" visibility="hidden"/></svg>`;
  const svg = el.firstChild, cross = svg.querySelector("#cross"), tip = $("tip"); let at = -1;
  const show = i => {
    at = Math.max(0, Math.min(pts.length - 1, i)); const p = pts[at], box = svg.getBoundingClientRect();
    cross.setAttribute("x1", x(at)); cross.setAttribute("x2", x(at)); cross.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${fmtDate(p.date)}</b><br>Day ${inr(p.pnl)}<br>Running total ${inr(p.total)}<br>${plural(p.trades_taken, "trade")} taken${p.clean ? "" : "<br>Broke a rule"}`;
    tip.style.display = "block";
    const left = box.left + x(at); tip.style.left = (left + 14 + tip.offsetWidth > innerWidth - 8 ? left - 14 - tip.offsetWidth : left + 14) + "px"; tip.style.top = box.top + 12 + "px";
  };
  const hide = () => { tip.style.display = "none"; cross.setAttribute("visibility", "hidden"); };
  const idx = e => Math.floor((e.clientX - svg.getBoundingClientRect().left - L) / band);
  svg.onpointermove = e => show(idx(e)); svg.onpointerleave = hide; svg.onblur = hide;
  svg.onclick = e => { hide(); openDay(pts[Math.max(0, Math.min(pts.length - 1, idx(e)))].date); };
  svg.onkeydown = e => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { e.preventDefault(); show(at < 0 ? pts.length - 1 : at + (e.key === "ArrowRight" ? 1 : -1)); }
    else if (e.key === "Enter" && at >= 0) { hide(); openDay(pts[at].date); }
  };
}

/* ---------- Calendar and weekly notes ---------- */
function renderCalendar() {
  const days = Object.fromEntries(report.days.map(d => [d.date, d])), weeks = Object.fromEntries(report.weekly.map(w => [w.week_start, w]));
  const inMonth = report.days.filter(d => d.date.startsWith(month)), first = D(month + "-01"), sum = inMonth.reduce((a, d) => a + d.pnl, 0), broke = inMonth.filter(d => !d.clean).length;
  $("calTitle").textContent = first.toLocaleDateString("en-IN", { month: "long", year: "numeric" });
  $("calSum").innerHTML = inMonth.length ? `<span class="${cls(sum)}">${inr(sum)}</span> over ${plural(inMonth.length, "trading day")}, rules broken on ${broke}` : "No trades this month";
  $("calCard").hidden = !inMonth.length; $("calCard").dataset.reportCard = month;
  $("calPrev").disabled = !report.days.length || month <= report.days[0].date.slice(0, 7);
  $("calNext").disabled = !report.days.length || month >= report.days[report.days.length - 1].date.slice(0, 7);
  const start = new Date(first); start.setDate(1 - (first.getDay() + 6) % 7);
  const rows = []; let maxAbs = 1;
  for (let c = new Date(start); iso(c).slice(0, 7) <= month;) {
    const row = []; for (let i = 0; i < 7; i++) { row.push(iso(c)); if (days[iso(c)]) maxAbs = Math.max(maxAbs, Math.abs(days[iso(c)].pnl)); c.setDate(c.getDate() + 1); }
    rows.push(row);
  }
  const weekend = rows.some(r => days[r[5]] || days[r[6]]), n = weekend ? 7 : 5;
  const amount = v => `<span class="a ${cls(v)}">${inr(v).replace("₹", '<span class="rs">₹</span>')}</span>`;
  $("cal").style.gridTemplateColumns = `repeat(${n + 1}, minmax(0, 1fr))`;
  $("cal").innerHTML = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].slice(0, n).concat("Week").map(x => `<div class="dow">${x}</div>`).join("") +
    rows.filter(r => r.slice(0, n).some(d => d.startsWith(month))).map(r => r.slice(0, n).map(d => {
      const x = days[d], num = +d.slice(8), out = d.startsWith(month) ? "" : " out";
      if (!x) return `<div class="cell none${out}"><span class="d">${num}</span></div>`;
      const tint = Math.round(9 + 20 * Math.abs(x.pnl) / maxAbs);
      return `<button class="cell${out}" data-day="${d}" style="background:color-mix(in srgb, var(${x.pnl >= 0 ? "--pos" : "--neg"}) ${tint}%, var(--surface))" aria-label="${fmtDate(d)}, ${inr(x.pnl)}, ${plural(x.trades_taken, "trade")}${x.clean ? "" : ", broke a rule"}"><span class="d">${num}</span>${x.clean ? "" : '<span class="brk"></span>'}${amount(x.pnl)}<span class="t">${plural(x.trades_taken, "trade")}</span></button>`;
    }).join("") + (weeks[r[0]] ? `<button class="cell week" data-week="${r[0]}" aria-pressed="${r[0] === week}" aria-label="Week of ${fmtDate(r[0])}, ${inr(weeks[r[0]].pnl)}">${amount(weeks[r[0]].pnl)}<span class="t">${plural(weeks[r[0]].trades, "trade")}</span></button>` : `<div></div>`)).join("");
  const w = weeks[week];
  $("weekNotes").innerHTML = w ? `<h2>Week of ${fmt(w.week_start, { day: "numeric", month: "long" })}</h2><div class="amount ${cls(w.pnl)}">${inr(w.pnl)}</div><ul>${w.notes.map(x => `<li>${esc(x)}</li>`).join("")}</ul><p class="note" style="margin-top:14px">Pick a week in the calendar to read its summary. It describes what you did; it is not trading advice.</p>` : `<h2>Weekly summary</h2><p class="sub">Your first week of trades will be summed up here.</p>`;
}
function shiftMonth(n) {
  const d = D(month + "-01"); d.setMonth(d.getMonth() + n); month = iso(d).slice(0, 7);
  const w = report.weekly.filter(x => x.week_end.slice(0, 7) === month || x.week_start.slice(0, 7) === month); if (w.length) week = w[w.length - 1].week_start;
  renderCalendar();
}

/* ---------- Patterns and rule audit ---------- */
function renderPatterns(r) {
  const confBadge = c => c === "strong" ? `<span class="badge strong">${CONF.strong}</span>` : c === "leaning" ? `<span class="badge flag">${CONF.leaning}</span>` : c === "early" ? `<span class="badge">${CONF.early}</span>` : "";
  const order = { strong: 0, leaning: 1, early: 2 };
  const list = r.patterns.slice().sort((a, b) => (!a.count - !b.count) || (a.loss_only || 0) - (b.loss_only || 0) || (order[a.conf] ?? 3) - (order[b.conf] ?? 3) || a.pnl - b.pnl);
  const waiting = p => p.open ? `<p class="note mt-1">${p.open} still open, so there's no result for ${p.open === 1 ? "it" : "them"} yet.</p>` : "";
  const list1 = p => p.label && p.trade_ids.length !== p.count ? `<p class="note mt-1">Filled or closed in parts, so the list shows ${plural(p.trade_ids.length, "trade")}.</p>` : "";
  const story = p => p.loss_only ? `<p class="note">Every trade here is a loss by definition, so there's no win rate to compare. This isn't what the habit cost you: without price history, the app can't know what an earlier exit would have saved.</p>`
    : `<div class="cmp"><div class="note">Win rate</div>
         <div class="r"><span>These ${p.unit ? p.unit[1] : "trades"}</span><span class="track"><i style="width:${p.win_rate}%"></i></span><b>${pct(p.win_rate)}</b></div>
         <div class="r other"><span>Your others</span><span class="track"><i style="width:${p.others_win_rate || 0}%"></i></span><b>${pct(p.others_win_rate)}</b></div></div>
       ` + (p.estimate ? `<p class="note">An estimate: the share of each result that came from the quantity above your usual, winners and losers alike. In full, ${p.count === 1 ? "this entry" : "these entries"} netted ${inr(p.trades_net)}. Without the extra size your total would be about ${inr(p.pnl_without)}.</p>`
      : `<p class="note">Averaged ${inr(p.avg_pnl)} ${p.unit ? "an " + p.unit[0] : "a trade"}, against ${inr(p.others_avg_pnl)} on your others. Without them your total would be ${inr(p.pnl_without)}.</p>`)
      + (p.key === "averaging_down" ? `<p class="note mt-1">An add always starts at a better price than your average, so a profit here doesn't show that the whole position did well.</p>` : "");
  $("patternCards").innerHTML = list.map(p => `<article class="card"><div class="row-top"><h3>${esc(p.title)}</h3>${p.count ? confBadge(p.conf) : ""}</div><p class="sub">${esc(p.explain)}</p>` + (!p.enabled
    ? `<p style="margin-top:14px">This rule is off. <a class="linkbtn" href="#rulesSec">Set it in Settings</a> to measure it.</p>`
    : !p.count ? `<div class="habit-num"><span class="amount-l">${p.open ? "No result yet" : "None"}</span></div>${p.open ? waiting(p) : `<p class="note">${p.judged === 0 ? "Not checked yet: it takes 10 earlier trades in the same index or stock to know your usual." : "No trades matched this habit."}</p>`}`
    : `${p.label ? `<p class="note" style="margin-top:14px">${esc(p.label)}</p>` : ""}<div class="habit-num"${p.label ? ` style="margin-top:2px"` : ""}><span class="amount-l ${cls(p.pnl)}">${inr(p.pnl)}</span><span class="note">from ${units(p)}</span></div>
       ${story(p)}
       ${p.driven ? `<p class="note mt-1"><b>Mostly one ${(p.unit || ["trade"])[0]}:</b> without the biggest (${inr(p.top_net)}), ${p.label ? "this would be" : "these trades netted"} ${inr(p.without_top)}.</p>` : ""}${p.label ? waiting(p) + list1(p) : ""}
       ${p.key === "expiry_day" && !r.settings.no_expiry ? `<p class="note mt-1">Your no-expiry rule is off; this is measured anyway.</p>` : ""}
       <div class="btns"><button class="btn ghost" data-pattern="${p.key}">See these trades</button></div>`) + `</article>`).join("");
}
/* ---------- Where your results come from ---------- */
let groupLists = [];   // trades behind each clickable group, by position
function renderResults(I) {
  if (!I) return;
  $("splitsNote").textContent = `Your trades split different ways. Because ${I.splits_checked || "several"} groups are checked at once, a gap has to be bigger to count as strong evidence, and a split that mostly repeats a habit (such as expiry-day trades) is shown as that. Groups with fewer than 10 trades are too few to judge. Click a group to see its trades.`;
  groupLists = [];
  const seeBtn = (ids, title, label = "See trades") => ids && ids.length ? (groupLists.push({ ids, title }), `<div class="btns"><button class="btn ghost" data-group="${groupLists.length - 1}">${label}</button></div>`) : "";
  const early = c => c === "early" ? `<span class="badge">${CONF.early}</span>` : "";
  const fact = (title, big, tone, f, btn) => `<article class="card fact"><div class="row-top"><h3>${title}</h3>${early(f.conf)}</div><div class="big ${tone || ""}">${big}</div><p>${esc(f.text)}</p>${btn || ""}</article>`;
  const cards = [];
  const w = I.with_rules, b = I.best_day, c = I.charges, h = I.holding, z = I.size_after_loss;
  if (w) cards.push(fact("If you'd followed every rule", inr(w.with_rules), cls(w.with_rules), w, seeBtn(w.trade_ids, "Trades that broke a rule")));
  if (b) cards.push(fact("Your best day", b.share_pct !== null && b.share_pct <= 100 ? `${b.share_pct}%<span class="note"> of your total</span>` : inr(b.pnl), "", b, `<div class="btns"><button class="btn ghost" data-day="${b.date}">See that day</button></div>`));
  if (c) cards.push(fact("Charges", c.share_pct !== null ? `${c.share_pct}%<span class="note"> of gross</span>` : inr(c.total, false), "", c, seeBtn(c.trade_ids, "Profit eaten by charges")));
  if (h) cards.push(fact("Holding losers and winners", `${Math.round(h.losers_min)} <span class="note">min vs</span> ${Math.round(h.winners_min)} <span class="note">min</span>`, "", h));
  if (z) cards.push(fact("Size after a loss", `${z.ratio_after.toFixed(1)}×<span class="note"> your usual size</span>`, "", z, seeBtn(z.trade_ids, "Trades right after a loss")));
  $("factCards").innerHTML = cards.join("");

  const split = x => {
    const max = Math.max(1, ...x.groups.map(g => Math.abs(g.net)));
    const conf = x.finding.conf === "strong" ? `<span class="badge strong">${CONF.strong}</span>` : x.finding.conf === "leaning" ? `<span class="badge flag">${CONF.leaning}</span>` : x.finding.conf === "early" ? early("early")
      : x.finding.conf === "overlap" ? `<span class="badge">Same as ${esc(x.finding.overlaps)} trades</span>` : "";
    const notes = x.groups.filter(g => g.driven).map(g => `<p class="note mt-1">* ${esc(g.label)}: one trade (${inr(g.top_net)}) makes up most of this; without it, ${inr(g.without_top)}.</p>`).join("");
    return `<article class="card"><div class="row-top"><h3>${esc(x.title)}</h3>${conf}</div><p class="note">${esc(x.explain)}</p><p class="finding">${esc(x.finding.text)}</p>
      <div class="grp"><span class="h">Group (trades)</span><span></span><span class="h r">Net</span><span class="h r">Won</span>` +
      x.groups.map(g => {
        groupLists.push({ ids: g.trade_ids, title: `${x.title}: ${g.label}` });
        const wd = Math.abs(g.net) / max * 50;
        return `<div class="${g.conf === "early" ? "early" : ""}" ${g.conf === "early" ? 'title="Too few trades to judge"' : ""}><button class="lab" data-group="${groupLists.length - 1}">${esc(g.label)} <small>(${g.n})</small></button>
          <span class="track"><span class="fill" style="width:${wd}%;background:var(${g.net >= 0 ? "--pos);left:50%;border-radius:0 4px 4px 0" : "--neg);right:50%;border-radius:4px 0 0 4px"}"></span></span>
          <span class="r ${cls(g.net)}">${inr(g.net)}${g.driven ? "*" : ""}</span><span class="r">${pct(g.win_rate)}</span></div>`;
      }).join("") + `</div>${notes}</article>`;
  };
  const m = I.mood;
  const moodCard = m.ready ? split(m) : `<article class="card"><h3>By mood</h3><p class="note">The mood you noted on each trade.</p>
    <p class="finding">${esc(m.text || `${m.noted} of ${m.needed} trades have a mood so far. Open any trade and pick how you felt; your results by mood appear once ${m.needed} trades have one.`)}</p>
    <div class="meter" role="meter" aria-label="Trades with a mood" aria-valuemin="0" aria-valuemax="${m.needed}" aria-valuenow="${Math.min(m.noted, m.needed)}"><div style="width:${Math.min(1, m.noted / m.needed) * 100}%"></div></div>
    <div class="btns" style="margin-top:12px"><button class="btn ghost" data-go-trades="none">Pick trades to add a mood to</button></div></article>`;
  const all = I.breakdowns.map(split).concat(moodCard).filter(Boolean);
  $("splitCards").innerHTML = [0, 1].map(col => `<div class="col">${all.map((x, i) => x.replace("<article", `<article style="order:${i}"`)).filter((_, i) => i % 2 === col).join("")}</div>`).join("");
}

/* ---------- Notes ---------- */
let noteDirty = false;
async function saveNote(quiet) {
  const f = $("noteForm"); if (!f) return;
  const pressed = f.querySelector('[data-mood][aria-pressed="true"]');
  const body = { key: f.dataset.key, mood: pressed ? pressed.dataset.mood : null, text: $("noteText").value };
  noteDirty = false; $("noteState").textContent = "Saving…";
  const r = await post("/api/note", body);
  if (!r) { noteDirty = true; return; }
  render(r);
  if ($("noteForm") === f) $("noteState").textContent = "Saved in this browser only.";
  if (quiet) toast("Note saved.");
}
$("panel").addEventListener("input", e => { if (e.target.id === "noteText") { noteDirty = true; $("noteState").textContent = "Not saved yet"; } });
$("panel").addEventListener("submit", e => { e.preventDefault(); saveNote(false); });
$("panel").addEventListener("close", () => { if (noteDirty) saveNote(true); });

function renderSetups(r) {
  const rk = r.risk || {}, rows = r.by_setup || [];
  $("tagCount").textContent = `${rk.with_setup || 0} of ${plural(rk.trades || 0, "trade")} ${(rk.with_setup || 0) === 1 ? "has" : "have"} a setup and ${rk.with_stop || 0} ${(rk.with_stop || 0) === 1 ? "has" : "have"} a stop${rk.late ? ` (${rk.late} added after the exit)` : ""}. Tag trades from a trade's details, or select several on Trades.`;
  const riskCard = rk.avg_r === null || rk.avg_r === undefined
    ? `<article class="card"><h3>Planned risk</h3><p class="finding">${esc(rk.empty || "No stops yet.")}</p><p class="note">Stops typed in after a trade closes count only when you include them in Settings, because the app can't know what you planned at the time. A default stop counts for trades entered after you save it.</p></article>`
    : `<article class="card"><div class="row-top"><h3>Planned risk</h3>${rk.enough ? "" : `<span class="badge">${CONF.early}</span>`}</div>
        <p class="note">${plural(rk.used, "trade")} with a stop${rk.include_late ? ", including ones added later" : rk.late ? `; ${rk.late} added later are left out` : ""}.</p>
        ${facts([["Average result", fmtR(rk.avg_r), cls(rk.avg_r)], ["Total planned risk", inr(rk.planned_risk, false)], ["Losses beyond the stop", `${rk.beyond} of ${rk.used}`, rk.beyond ? "neg" : ""]].concat(rk.beyond_extra ? [["Lost beyond the plan", inr(-rk.beyond_extra), "neg"]] : []))}</article>`;
  const setupCard = !rows.length
    ? `<article class="card"><h3>By setup</h3><p class="finding">No trades are tagged with a setup yet.</p><p class="note">Open a trade and pick a setup, or select several trades on the Trades screen and set them at once.</p></article>`
    : `<article class="card"><h3>By setup</h3><p class="note">Setups with fewer than 10 trades are too few to judge.</p>
       <div class="tablewrap mt-1"><table class="setup-table"><thead><tr><th>Setup</th><th class="num">Trades</th><th class="num">Net P&amp;L</th><th class="num">Won</th><th class="num">Avg R</th></tr></thead><tbody>` +
       rows.map(x => { groupLists.push({ ids: x.trade_ids, title: `Setup: ${x.setup}` }); return `<tr class="${x.early ? "early" : ""}"><td><button class="linkbtn" data-group="${groupLists.length - 1}">${esc(x.setup)}</button>${x.early ? ` <span class="badge">Too few</span>` : ""}</td><td class="num">${x.n}</td><td class="num ${cls(x.net)}">${inr(x.net)}</td><td class="num">${x.win_rate}%</td><td class="num">${x.avg_r === null ? "–" : fmtR(x.avg_r)}${x.r_trades && x.r_trades < x.n ? ` <span class="note">(${x.r_trades})</span>` : ""}</td></tr>`; }).join("") +
       `</tbody></table></div></article>`;
  $("setupCards").innerHTML = setupCard + riskCard;
}

let commitPrefill = [];   // templates offered from Combined patterns, by position
function commitBtn(m, label) {
  if (!m || report.source === "sample") return "";
  commitPrefill.push(m);
  return `<button class="btn ghost" data-commit-from="${commitPrefill.length - 1}">${esc(label)}</button>`;
}
function renderCombos(c) {
  commitPrefill = [];
  const box = $("comboCards"); if (!box) return;
  if (!c || !c.leads.length) {
    $("comboNote").textContent = "";
    box.innerHTML = `<div class="card empty" style="grid-column:1/-1">No combination stands out yet. ${c ? `Checked ${c.checked} combinations of time of day, expiry day, calls or puts, weekday and index.` : ""} A combination needs at least 10 trades, has to differ clearly from both of its parent groups, and must still hold without its best and worst trade.</div>`;
    return;
  }
  box.innerHTML = c.leads.map(x => {
    groupLists.push({ ids: x.trade_ids, title: x.label });
    const row = (label, v, me) => `<div class="${me ? "me" : ""}"><span>${esc(label)} <span class="note">(${v.n})</span></span><b class="${cls(v.net)}">${inr(v.net)}</b><b>${v.win_rate}% won</b></div>`;
    return `<article class="card combo"><div class="row-top"><h3>${esc(x.label)}</h3><span class="badge flag">${esc(x.tag)}</span></div>
      <div class="habit-num"><span class="amount-l ${cls(x.net)}">${inr(x.net)}</span><span class="note">from ${plural(x.n, "trade")}, ${x.win_rate}% won</span></div>
      <p class="note">Did ${x.direction} than the rest of both groups it belongs to:</p>
      <div class="vs">${row(x.label, x, true)}${x.parents.map(p => row(p.rest_label, p)).join("")}</div>
      <p class="note mt-1">Without its best and worst trade: ${plural(x.trimmed.n, "trade")}, ${inr(x.trimmed.net)}, ${x.trimmed.win_rate}% won. The direction holds.</p>
      ${(x.also || []).map(o => `<p class="note mt-1"><b>Overlaps with:</b> ${esc(o.label)} (${plural(o.n, "trade")}, ${inr(o.net)}, ${o.win_rate}% won). ${o.shared} of those trades are in this lead, so it isn't shown separately.</p>`).join("")}
      <div class="btns" style="margin-top:14px"><button class="btn ghost" data-group="${groupLists.length - 1}">See these trades</button>${commitBtn(x.commitment, "Test this as a commitment")}${(x.also || []).map(o => commitBtn(o.commitment, `Test “${o.label.toLowerCase()}” as a commitment`)).join("")}</div></article>`;
  }).join("");
  $("comboNote").textContent = `Checked ${c.checked} combinations; ${c.leads.length === 1 ? "this one meets" : `these ${c.leads.length} meet`} the bar. Ranked by the size of their net P&L.`;
}

function renderAudit(list, rules) {
  const cards = list.map((a, i) => {
    const tone = a.verdict === "protects" ? "pos" : a.verdict === "costs" ? "neg" : "";
    let bars = "";
    if (a.id === "limit") {
      const alts = a.bars || a.alts, max = Math.max(1, ...alts.map(x => Math.abs(x.net)));
      bars = `<div class="bars">` + alts.map(x => {
        const w = Math.abs(x.net) / max * 50, cur = x.limit === rules.max_trades;
        return `<div class="bar ${cur ? "current" : ""}"><span>Limit ${x.limit}${cur ? " (yours)" : ""}</span><span class="track"><span class="fill" style="width:${w}%;background:var(${x.net >= 0 ? "--pos);left:50%;border-radius:0 4px 4px 0" : "--neg);right:50%;border-radius:4px 0 0 4px"}"></span></span><span class="num ${cls(x.net)}">${inr(x.net)}</span></div>`;
      }).join("") + `<p class="note">Each bar is what the trades a limit would block went on to make. Green: they made money, so that limit would have cost you. Red: they lost money, so it would have protected you.</p></div>`;
    }
    return `<article class="card audit" style="order:${i}"><div class="row-top"><div><h3>${esc(a.name)}</h3><p class="note">${esc(a.setting)}</p></div>
        <div class="badges" style="justify-content:flex-end"><span class="badge ${a.on ? "good" : ""}">${a.on ? "On" : "Off"}</span><span class="badge ${a.conf === "strong" ? "strong" : a.conf === "leaning" ? "flag" : ""}">${CONF[a.conf]}</span></div></div>
      <p class="head">${esc(a.headline)}</p><div class="amount-l ${tone}">${inr(a.amount, false)}</div>
      <p class="line">${plural(a.n, "trade")} on ${plural(a.days, "day")}${a.n ? ` · won ${a.win_rate}% vs ${a.base_win}%` : ""}</p>
      ${a.robustness ? `<p class="line">${esc(a.robustness.text)}</p>` : ""}
      <div class="meter" role="meter" aria-label="Evidence" aria-valuemin="0" aria-valuemax="30" aria-valuenow="${Math.min(a.n, 30)}"><div style="width:${a.evidence.fill * 100}%"></div></div><p class="note">${esc(a.evidence.text)}</p>
      ${bars}<div class="say">${a.coach.map(c => `<p>${esc(c)}</p>`).join("")}${a.action || a.n ? `<div class="btns">${a.action ? `<button class="btn" data-action="${i}">${esc(a.action.label)}</button>` : ""}${a.n ? `<button class="btn ghost" data-auditlist="${i}">See these trades</button>` : ""}</div>` : ""}</div></article>`;
  });
  // Two separate columns, so a tall card doesn't leave a gap beside it. Phones show one column in the original order.
  $("audits").innerHTML = [0, 1].map(c => `<div class="col">${cards.filter((_, i) => i % 2 === c).join("")}</div>`).join("");
}

/* ---------- Trades ---------- */
function setupOptions(first) {
  return (first ? `<option value="">${first}</option>` : "") + (report.settings.setups || []).map(x => `<option value="${esc(x)}">${esc(x)}</option>`).join("");
}
function renderTradeFilters() {
  const opts = (el, first, list, val) => { el.innerHTML = `<option value="">${first}</option>` + list.map(([v, l]) => `<option value="${v}">${l}</option>`).join(""); el.value = list.some(([v]) => v === val) ? val : ""; return el.value; };
  const used = [...new Set(report.trades.flatMap(t => t.flags))], months = [...new Set(report.trades.map(t => t.in_date.slice(0, 7)))].sort().reverse();
  filter.flag = opts($("fFlag"), "Any habit", [["clean", "No habit flagged"]].concat(used.map(f => [f, FLAG[f] || f])), filter.flag);
  filter.month = opts($("fMonth"), "All months", months.map(m => [m, fmt(m + "-01", { month: "long", year: "numeric" })]), filter.month);
  const moods = Object.entries(report.moods || {});
  filter.mood = opts($("fMood"), "Any mood", [["noted", "Has a note or mood"], ["none", "No mood yet"]].concat(moods), filter.mood);
  const fs = $("fSetup"); fs.innerHTML = `<option value="">Any setup</option><option value="__none">No setup yet</option>` + setupOptions("");
  const usedSetups = [...new Set(report.trades.map(t => t.setup).filter(Boolean))];
  usedSetups.filter(x => !(report.settings.setups || []).includes(x)).forEach(x => fs.insertAdjacentHTML("beforeend", `<option value="${esc(x)}">${esc(x)} (removed from list)</option>`));
  fs.value = [...fs.options].some(o => o.value === filter.setup) ? filter.setup : (filter.setup = "");
  $("bulkSetup").innerHTML = setupOptions("") + `<option value="">No setup (clear)</option>`;
  $("fText").value = filter.text; $("fResult").value = filter.result;
}
function renderTrades() {
  const f = filter, words = f.text.toLowerCase().split(/\s+/).filter(Boolean);
  const setupOk = t => !f.setup || (f.setup === "__none" ? !t.setup : t.setup === f.setup);
  const moodOk = t => !setupOk(t) ? false : !f.mood || (f.mood === "noted" ? !!(t.mood || t.note) : f.mood === "none" ? !t.mood : t.mood === f.mood);
  const list = report.trades.filter(t => (!f.ids || f.ids.has(t.id)) && moodOk(t) && words.every(w => (t.name + " " + (t.note || "")).toLowerCase().includes(w)) && (!f.result || (f.result === "win" ? t.pnl > 0 : t.pnl < 0)) && (!f.flag || (f.flag === "clean" ? !t.flags.length : t.flags.includes(f.flag))) && (!f.month || t.in_date.startsWith(f.month)));
  const val = t => sort.key === "held" ? new Date(t.exit.replace(" ", "T")) - new Date(t.entry.replace(" ", "T")) : t[sort.key];
  list.sort((a, b) => { const x = val(a), z = val(b); return (x < z ? -1 : x > z ? 1 : a.id - b.id) * sort.dir; });
  const net = list.reduce((a, t) => a + t.pnl, 0), wins = list.filter(t => t.pnl > 0).length;
  const odd = (report.insights && report.insights.odd_times) || [];
  $("oddNote").hidden = !odd.length;
  $("oddNote").innerHTML = odd.length ? `${plural(new Set(odd.map(o => o.id)).size, "trade")} in your broker's file ${new Set(odd.map(o => o.id)).size === 1 ? "has a time" : "have times"} after the 15:30 close: ${odd.map(o => `<button class="linkbtn" data-trade="${o.id}">${esc(o.name)}, ${o.when} ${fmtTime(o.time)} on ${fmtDate(o.time)}</button>`).join(", ")}. Worth checking against your contract notes.` : "";
  $("filterNote").innerHTML = `<span><b>${plural(list.length, "trade")}</b>${f.ids ? ` from “${esc(f.idsTitle)}”` : ""}</span>` + (list.length ? `<span>Net <b class="${cls(net)}">${inr(net)}</b></span><span>Won <b>${Math.round(100 * wins / list.length)}%</b></span>` : "");
  if (f.ids && list.some(t => t.strategy)) $("filterNote").insertAdjacentHTML("beforeend", `<span>Strategies are listed by contract here, so this win rate is per contract</span>`);
  $("clearFilter").hidden = !(f.ids || f.text || f.result || f.flag || f.month || f.mood || f.setup);
  const rk = report.risk || {};
  $("filterNote").insertAdjacentHTML("beforeend", `<span>${rk.with_setup || 0} of ${rk.trades || 0} ${(rk.with_setup || 0) === 1 ? "has" : "have"} a setup · ${rk.with_stop || 0} ${(rk.with_stop || 0) === 1 ? "has" : "have"} a stop</span>`);
  [...picked].forEach(k => { if (!report.trades.some(t => t.note_key === k)) picked.delete(k); });
  $("bulkBar").hidden = !picked.size; $("bulkCount").textContent = `${plural(picked.size, "trade")} selected`;
  const th = (key, label, c = "") => `<th class="${c}" aria-sort="${sort.key === key ? (sort.dir > 0 ? "ascending" : "descending") : "none"}"><button data-sort="${key}">${label}${sort.key === key ? (sort.dir > 0 ? " ↑" : " ↓") : ""}</button></th>`;
  $("tradeTable").innerHTML = !list.length ? `<tbody><tr><td class="empty" style="grid-column:1/-1">No trades match. Try clearing a filter.</td></tr></tbody>` :
    `<thead><tr><th class="c-pick"><input type="checkbox" class="pick" id="pickAll" aria-label="Select all trades shown" ${list.length && list.every(t => picked.has(t.note_key)) ? "checked" : ""}></th>${th("entry", "Date")}${th("name", "Instrument")}${th("qty", "Qty", "num")}<th class="num">In and out</th>${th("held", "Held")}${th("pnl", "Net P&amp;L", "num")}<th>Mood and habits</th></tr></thead><tbody>` +
    list.map(t => `<tr class="click" data-trade="${t.id}"><td class="c-pick"><input type="checkbox" class="pick" data-pick="${esc(t.note_key)}" aria-label="Select ${esc(t.name)}" ${picked.has(t.note_key) ? "checked" : ""}></td><td class="c-date">${fmtDate(t.entry)}${t.time_known ? ` <span class="s">${fmtTime(t.entry)}</span>` : ""}</td>
      <td class="c-name"><button class="linkbtn">${esc(t.name)}</button>${t.note ? `<svg class="noteicon" role="img" aria-label="Has a note"><title>${esc(t.note.slice(0, 120))}</title><use href="#i-note"/></svg>` : ""}</td><td class="num c-qty">${t.qty}</td><td class="num c-px">${price(t.avg_entry)} → ${price(t.avg_exit)}</td>
      <td class="c-held">${held(t)}</td><td class="num c-pnl ${cls(t.pnl)}"><b>${inr(t.pnl)}</b>${t.plan && (report.settings.include_late_stops || !t.plan.late) ? `<br><span class="s">${fmtR(t.plan.r)}</span>` : ""}</td><td class="c-flags"><span class="badges">${t.strategy ? `<span class="badge strong">${esc(strategyOf(t).name)}</span>` : ""}${t.setup ? `<span class="badge">${esc(t.setup)}</span>` : ""}${moodTag(t)}${t.chart ? `<span class="badge">Chart</span>` : ""}${flags(t)}</span></td></tr>`).join("") + `</tbody>`;
}
function renderTradeTables(r) {
  const none = t => `<tbody><tr><td class="empty">${t}</td></tr></tbody>`;
  $("breaks").innerHTML = r.rule_breaks.length ? `<thead><tr><th>Date</th><th>Rule</th><th>What happened</th></tr></thead><tbody>` + r.rule_breaks.slice().reverse().map(b => `<tr class="click" data-day="${b.date}"><td><button class="linkbtn">${fmtDate(b.date)}</button></td><td>${esc(b.rule)}</td><td class="wrap">${esc(b.detail)}</td></tr>`).join("") + `</tbody>` : none("No rule breaks in this data.");
  $("days").innerHTML = r.days.length ? `<thead><tr><th>Date</th><th class="num">Trades</th><th class="num">Net P&amp;L</th><th class="num">Win rate</th><th class="num">Lowest point</th><th>Rules</th></tr></thead><tbody>` + r.days.slice().reverse().map(d => `<tr class="click" data-day="${d.date}"><td><button class="linkbtn">${fmtDate(d.date)}</button></td><td class="num">${d.trades_taken}</td><td class="num ${cls(d.pnl)}"><b>${inr(d.pnl)}</b></td><td class="num">${pct(d.win_rate)}</td><td class="num">${inr(d.worst_point)}</td><td><span class="badges">${dayFlags(d)}</span></td></tr>`).join("") + `</tbody>` : none("No trading days in this data.");
  const op = r.open_positions;
  $("openSec").hidden = !op.length; $("noPositions").hidden = !!op.length;
  $("open").innerHTML = `<thead><tr><th>Instrument</th><th>Side</th><th class="num">Qty</th><th class="num">Avg price</th><th>Since</th><th>Note</th></tr></thead><tbody>` + op.map(p => `<tr><td>${esc(p.name)}</td><td>${p.direction === "LONG" ? "Bought" : "Sold"}</td><td class="num">${p.qty}</td><td class="num">${price(p.avg_price)}</td><td>${fmtDate(p.since)}</td><td class="wrap">${openHabitsOf(p.key)}${esc(p.note)}</td></tr>`).join("") + `</tbody>`;
}
const dayFlags = d => d.clean && !d.hit_loss_limit ? "Kept" : (d.broke_max_trades ? '<span class="badge flag">Over trade limit</span>' : "") + (d.hit_loss_limit ? '<span class="badge flag">Hit loss limit</span>' : "") + (!d.clean && !d.broke_max_trades && !d.hit_loss_limit ? '<span class="badge flag">Broke a rule</span>' : "");

/* ---------- Side panel: one day, or one trade ---------- */
const closeBtn = `<button class="btn ghost icon-only" data-close aria-label="Close"><svg class="icon" aria-hidden="true"><use href="#i-close"/></svg></button>`;
const tradeList = list => `<div class="list">${list.map(t => `<button data-trade="${t.id}"><span><span class="n">${esc(t.name)}</span><span class="note">${t.time_known ? fmtTime(t.entry) + ", " : ""}${held(t)}</span>${t.flags.length || t.mood || t.chart ? `<span class="badges" style="margin-top:4px">${moodTag(t)}${t.chart ? `<span class="badge">Chart</span>` : ""}${flags(t)}</span>` : ""}</span><span class="amt ${cls(t.pnl)}">${inr(t.pnl)}</span></button>`).join("")}</div>`;
// "Brokerage ₹1,863 · STT ₹1,056 · ..." with the small items grouped, so the line stays short.
function chargeLine(detail) {
  const L = (report && report.charge_labels) || {}, items = Object.entries(detail || {});
  if (!items.length || (items.length === 1 && items[0][0] === "estimate")) return "";
  const big = items.filter(([k, v]) => ["brokerage", "stt", "transaction", "gst"].includes(k));
  const rest = items.filter(([k]) => !["brokerage", "stt", "transaction", "gst"].includes(k)).reduce((a, [, v]) => a + v, 0);
  return big.map(([k, v]) => `${k === "transaction" ? "Exchange" : L[k] || k} ${inr(v, false, "₹")}`).concat(Math.round(rest) ? [`Other ${inr(rest, false)}`] : []).join(" · ");
}
const chargeRows = detail => Object.entries(detail || {}).map(([k, v]) => [`<span style="padding-left:14px">${esc((report.charge_labels || {})[k] || k)}</span>`, `<span class="note">${inr(v, false).replace(/^₹0$/, "₹" + v.toFixed(2))}</span>`]);
const facts = rows => `<div class="facts tnum">${rows.map(([k, v, c]) => `<div><span>${k}</span><b class="${c || ""}">${v}</b></div>`).join("")}</div>`;
const onDay = date => report.trades.filter(t => t.in_date === date || t.out_date === date).sort((a, b) => a.entry < b.entry ? -1 : a.entry > b.entry ? 1 : a.id - b.id);
function openPanel(html) {
  const p = $("panel"), keep = p.open && p.dataset.reopen === "1" ? p.scrollTop : 0;
  if (noteDirty) saveNote(true); noteDirty = false; p.innerHTML = html; p.scrollTop = keep; p.dataset.reopen = ""; if (!p.open) p.showModal();
  const pf = $("planForm"); if (!pf) return;
  const id = +pf.dataset.id, key = pf.dataset.key;
  const after = r => { if (r) { render(r); $("panel").dataset.reopen = "1"; openTrade(id); } };
  $("tSetup").value = (report.trades.find(t => t.id === id) || {}).setup || "";
  $("tSetup").onchange = async e => { const r = await post("/api/tags/setup", { keys: [key], setup: e.target.value || null }); after(r); if (r) toast(e.target.value ? `Tagged ${e.target.value}.` : "Setup cleared."); };
  pf.onsubmit = async e => { e.preventDefault(); const r = await post("/api/tags/stop", { key, stop: $("tStop").value || null }); after(r); if (r) toast($("tStop") && $("tStop").value ? "Stop saved." : "Stop cleared."); };
  const c = $("tStopClear"); if (c) c.onclick = async () => { const r = await post("/api/tags/stop", { key, stop: null }); after(r); if (r) toast("Stop cleared."); };
}
function openDay(date) {
  const d = report.days.find(x => x.date === date); if (!d) return;
  const breaks = report.rule_breaks.filter(b => b.date === date), list = onDay(date);
  openPanel(`<div class="dlg-head"><h2>${fmtLong(date)}</h2>${closeBtn}</div><div class="amount-l ${cls(d.pnl)}">${inr(d.pnl)}</div>
    ${facts([["Before charges", inr(d.gross)], ["Charges", inr(d.charges, false)], ...chargeRows(d.charges_detail), ["Trades taken", d.trades_taken + (d.still_open ? `, ${d.still_open} still open` : "")], ["Win rate", pct(d.win_rate)], ["Lowest point of the day", inr(d.worst_point)]])}
    ${breaks.length ? `<div class="msg" style="background:var(--flag-soft);color:var(--flag-ink)">${breaks.map(b => `<p><b>${esc(b.rule)}.</b> ${esc(b.detail)}</p>`).join("")}</div>` : d.clean ? `<div class="msg ok">You kept every rule this day.</div>` : `<div class="msg" style="background:var(--flag-soft);color:var(--flag-ink)">A trade this day broke one of your rules.</div>`}
    ${report.replays[date].events.length ? `<button type="button" class="btn ghost" style="margin:14px 0 22px" data-replay="${date}">Replay this day</button>` : ""}
    <h3>Trades</h3>${tradeList(list)}
    ${report.open_entries.filter(t => t.in_date === date).map(t => `<p class="note mt-1">Still open: <b>${esc(t.name)}</b>, ${t.direction === "LONG" ? "bought" : "sold"} ${t.qty} at ${price(t.avg_entry)}${t.time_known ? `, ${fmtTime(t.entry)}` : ""}.</p>${openHabits([t])}`).join("")}`);
}
function planBox(t) {
  const p = t.plan, side = t.direction === "LONG" ? `You bought at ${price(t.avg_entry)}, so the stop must be below that.` : `You sold at ${price(t.avg_entry)}, so the stop must be above that.`;
  const known = (report.settings.setups || []).includes(t.setup) || !t.setup;
  let info = `<p class="note mt-1">No stop yet.</p>`;
  if (p) {
    const when = p.kind === "default" ? `<span class="badge">Default stop</span> from your default saved before this trade.`
      : p.late ? `<span class="badge flag">Added later</span> entered ${fmtDate(p.entered)} ${fmtTime(p.entered.replace("T", " "))}, after the exit. Left out of the headline risk numbers unless you include them in Settings.`
      : `Entered ${fmtDate(p.entered)} ${fmtTime(p.entered.replace("T", " "))}, before the exit.`;
    info = `<p class="note mt-1">${when}</p>${facts([["Stop", price(p.stop)], ["Planned risk", inr(p.risk, false)], ["Result", fmtR(p.r), cls(p.r)]].concat(p.beyond_stop ? [["Loss beyond the stop", "Yes", "neg"]] : []))}`;
  }
  return `<form class="notebox" id="planForm" data-key="${esc(t.note_key)}" data-id="${t.id}">
    <h3>Plan</h3>
    <div class="plan-row">
      <label>Setup<select class="field" id="tSetup">${!known ? `<option value="${esc(t.setup)}">${esc(t.setup)} (removed from list)</option>` : ""}<option value="">No setup</option>${setupOptions("")}</select></label>
      <label>Planned stop<span class="unit">₹ <input type="number" step="any" min="0" id="tStop" value="${p && p.kind === "manual" ? p.stop : ""}" placeholder="${p && p.kind === "default" ? p.stop : "Price"}"></span></label>
      <button class="btn">Save stop</button>${p && p.kind === "manual" ? `<button type="button" class="btn ghost" id="tStopClear">Clear</button>` : ""}
    </div>
    <p class="note mt-1">${side}</p>${info}</form>`;
}
function openTrade(id) {
  const t = report.trades.find(x => x.id === id); if (!t) return;
  const others = onDay(t.in_date).filter(x => x.id !== id), when = s => fmtDate(s) + (t.time_known ? ", " + fmtTime(s) : "");
  openPanel(`<div class="dlg-head"><div><h2>${esc(t.name)}</h2><p class="note">${t.direction === "LONG" ? "Bought, then sold" : "Sold, then bought back"}, ${t.qty} qty</p></div>${closeBtn}</div>
    <div class="amount-l ${cls(t.pnl)}">${inr(t.pnl)}</div>${t.flags.length ? `<div class="badges" style="margin-top:8px">${flags(t)}</div>` : ""}
    ${chartBox(t)}
    <form class="notebox" id="noteForm" data-key="${esc(t.note_key)}" data-id="${t.id}">
      <h3>How were you feeling?</h3>
      <div class="moods" role="group" aria-label="Mood">${Object.entries(report.moods || {}).map(([k, v]) => `<button type="button" data-mood="${k}" aria-pressed="${t.mood === k}">${esc(v)}</button>`).join("")}</div>
      <label for="noteText" class="note">Note: why you took it, what happened</label>
      <textarea class="field" id="noteText" maxlength="2000" placeholder="e.g. Entered on a breakout, exited early because I was nervous">${esc(t.note || "")}</textarea>
      <div class="note-foot"><button class="btn" id="noteSave">Save note</button><span class="note" id="noteState" aria-live="polite">Saved in this browser only.</span></div>
    </form>
    ${planBox(t)}
    ${facts([["In", `${price(t.avg_entry)}<br><span class="note">${when(t.entry)}</span>`], ["Out", t.expired ? "Expired worthless" : `${price(t.avg_exit)}<br><span class="note">${when(t.exit)}</span>`], ["Held for", held(t)], ["Before charges", inr(t.gross)], ["Charges", inr(t.charges, false)], ...chargeRows(t.charges_detail)])}
    ${oddTime(t).map(o => `<div class="msg" style="background:var(--flag-soft);color:var(--flag-ink)">Your broker's file records the ${o.when} at <b>${fmtTime(o.time)}</b>, after the 15:30 close. The app shows it exactly as the file has it. Check it against your contract note for ${fmtDate(o.time)}.</div>`).join("")}
    <h3>When you took it</h3>${facts([["Trade of the day", `Number ${t.nth}`]].concat(t.time_known ? [["Day's booked P&L before it", inr(t.day_pnl_before), cls(t.day_pnl_before)]] : [], t.revenge_gap_min !== null && t.revenge_gap_min !== undefined ? [["Time since your last loss", `${Math.round(t.revenge_gap_min)} min`]] : []))}
    ${strategyOf(t) ? (s => `<h3>Part of a strategy: ${esc(s.name.toLowerCase())}</h3><p class="note">${esc(s.about)} ${s.net === null ? "It's still open, so there's no result yet." : `As one trade: <b class="${cls(s.net)}">${inr(s.net)}</b>.`}</p>${stLegs(s)}<div class="panel-st">${stBtn(s)}</div>`)(strategyOf(t)) : ""}
    <h3>Trades like this, before you took it</h3>${likeThis(report.similar.entries[t.id], t.id, true)}
    ${others.length ? `<h3>Other trades that day</h3>${tradeList(others)}` : `<p class="note">Your only trade that day.</p>`}`);
  fillChart();
}

/* ---------- Strategies and pattern notes ---------- */
/* Option strategies: contracts held together, shown as one trade. Matched in strategies.py. */
const strategyOf = t => t.strategy ? report.strategies.list.find(s => s.id === t.strategy) : null;
const stLegs = s => `<ul class="st-legs">${s.legs.map(l => `<li><span>${l.direction === "LONG" ? "Bought" : "Sold"} ${l.qty} ${l.id ? `<button type="button" class="linkbtn" data-trade="${l.id}">${esc(l.name)}</button>` : esc(l.name)}<br><span class="note">${price(l.avg_entry)} → ${l.id === null ? "still open" : l.expired ? "expired worthless" : price(l.avg_exit)}</span></span><b class="tnum nw ${cls(l.net)}">${l.net === null ? "–" : inr(l.net)}</b></li>`).join("")}</ul>`;
const stBtn = (s, apart) => `<button type="button" class="linkbtn" data-st="${apart ? "join" : "split"}" data-refs="${esc(JSON.stringify(s.refs))}">${apart ? "Count as one trade" : "Count separately"}</button>`;
function renderStrategies(r) {
  const S = r.strategies, card = (s, apart) => `<article class="card"><div class="st-head"><h3>${esc(s.name)}, ${esc(s.on)}</h3><b class="tnum nw ${cls(s.net)}">${s.net === null ? "Still open" : inr(s.net)}</b></div>
    <p class="note">${fmtDate(s.entry)}, ${fmtTime(s.entry)}${s.exit ? ` to ${s.exit.slice(0, 10) === s.in_date ? "" : fmtDate(s.exit) + ", "}${fmtTime(s.exit)}` : ""}</p>${stLegs(s)}${stBtn(s, apart)}</article>`;
  $("stTypes").innerHTML = S.types.length ? S.types.map(x => {
    groupLists.push({ ids: x.trade_ids, title: x.name + "s" });
    const v = LIKE[x.verdict];
    return `<article class="card"><h3>${esc(x.name)} <span class="badge ${v[0]}">${v[1]}</span></h3><p class="note">${esc(x.about)}</p>${x.n ? `<div class="habit-num" style="flex-wrap:wrap"><span class="amount-l ${cls(x.net)}">${inr(x.net)}</span><span class="note">from ${x.n}, ${x.win_rate}% won, <span class="nw">${inr(x.avg)}</span> on average</span></div>
      <p class="note">${x.n < S.min ? `It takes ${S.min} finished ones to say anything useful.` : x.driven ? `Most of this result is one of them. Without it: ${inr(x.without_top)}.` : `Without the biggest one: ${inr(x.without_top)}.`}${x.open ? ` ${x.open} still open.` : ""}</p><button type="button" class="linkbtn" data-group="${groupLists.length - 1}">See these trades</button>` : `<p class="note mt-1">None finished yet. ${x.open} still open.</p>`}</article>`; }).join("")
    : `<div class="card empty" style="grid-column:1/-1">No strategies in your trades yet. When you hold a matching set together, such as a bought call and a bought put, it shows up here by itself.</div>`;
  $("stNote").textContent = S.types.length && S.single.n ? `For comparison, your ${plural(S.single.n, "single trade")} won ${S.single.win_rate}% and averaged ${inr(S.single.avg)}. Win rates on the other screens still count each contract. A record of the past, not a prediction.` : "";
  $("stListSec").hidden = !S.list.length; $("stList").innerHTML = S.list.slice().reverse().map(s => card(s)).join("");
  $("stApartSec").hidden = !S.separate.length; $("stApart").innerHTML = S.separate.slice().reverse().map(s => card(s, true)).join("");
}
async function saveStrategy(b) {
  const separate = b.dataset.st === "split";
  b.disabled = true; const r = await post("/api/strategies", { refs: JSON.parse(b.dataset.refs), separate }); b.disabled = false; if (!r) return;
  if ($("panel").open) $("panel").close();
  render(r); toast(separate ? "Counted as separate trades. You can undo this in Patterns, Strategies." : "Counted as one trade.");
}

/* How earlier trades like this one had gone. Past results only; see similar.py. */
const LIKE = { profit: ["good", "Profitable so far"], loss: ["bad", "Loss-making so far"], one: ["", "Mostly one trade"], even: ["", "About even so far"], early: ["", "Too few to judge"] };
const likeThis = (lines, ref, full) => !lines || !lines.length ? `<p class="note">Your file has no time for this trade, so there's nothing to match it with.</p>` :
  `<ul class="like">${lines.map(l => `<li><b>${esc(l.label)}</b><span class="badge ${LIKE[l.verdict][0]}">${LIKE[l.verdict][1]}</span><br><span class="note">${esc(l.text)}${full && l.more ? " " + esc(l.more) : ""}${full && l.wider ? " Too few matched more closely, so this is a wider group." : ""}</span>${full && l.n ? ` <button type="button" class="linkbtn" data-like="${esc(l.key)}" data-ref="${esc(String(ref))}" data-title="${esc(l.label)}">See ${l.n === 1 ? "it" : "them"}</button>` : ""}</li>`).join("")}</ul>`;
/* One row per decision to enter: closing in parts or holding a strategy doesn't repeat the note. */
const entryName = t => { const s = strategyOf(t); return s ? `${esc(s.name)}, ${esc(s.on)}` : esc(t.name); };
const entriesOn = date => { const seen = {}; onDay(date).filter(t => t.in_date === date).forEach(t => { const k = t.strategy ? "s" + t.strategy : t.key + t.entry + t.direction; (seen[k] = seen[k] || { t, net: 0 }).net += t.net; }); return Object.values(seen).sort((a, b) => a.t.entry < b.t.entry ? -1 : a.t.entry > b.t.entry ? 1 : a.t.id - b.t.id); };
async function seeLike(b) {
  const ref = b.dataset.ref, x = await post("/api/similar", { ref: /^\d+$/.test(ref) ? +ref : ref, key: b.dataset.like }); if (!x) return;
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  showTrades({ ids: new Set(x.ids), idsTitle: b.dataset.title });
}

/* ---------- Settings ---------- */
const setVal = (id, v) => { const el = $(id); el.type === "checkbox" ? el.checked = !!v : el.value = v; };
function renderSettings(r) {
  const s = r.settings;
  $("setupChips").innerHTML = (s.setups || []).map(x => `<span>${esc(x)}<button type="button" data-del-setup="${esc(x)}" aria-label="Remove ${esc(x)}"><svg class="icon" aria-hidden="true"><use href="#i-close"/></svg></button></span>`).join("");
  setVal("defStop", s.default_stop_pct ?? ""); setVal("lateStops", s.include_late_stops);
  const h = (s.default_stop_history || []).slice(-1)[0];
  $("stopWhy").textContent = "A % of the entry premium. It applies only to trades entered after you save it, is labelled \"Default stop\", and you can override it on any trade. Leave empty to switch it off." + (h ? (h.pct ? ` Now ${h.pct}%, since ${fmtDate(h.from)} ${fmtTime(h.from.replace("T", " "))}.` : ` Off since ${fmtDate(h.from)}.`) : "");
  document.querySelectorAll("[data-rate]").forEach(i => i.value = (s.charge_rates || {})[i.dataset.rate] ?? "");
  setVal("maxTrades", s.max_trades_per_day); setVal("lossLimit", s.daily_loss_limit); setVal("window", s.revenge_window_minutes); setVal("noExpiry", s.no_expiry);
}
const on = (id, fn) => { const el = $(id); if (el) el.onclick = fn; };

/* ---------- Playbook ---------- */
function renderPlaybook(r) {
  const p = r.playbook, few = p.trades < 2 * p.min;
  const item = s => {
    groupLists.push({ ids: s.trade_ids, title: s.label });
    return `<div class="pb-item"><h4>${esc(s.label)}</h4>
      <div class="habit-num"><span class="amount-l ${cls(s.net)}">${inr(s.net)}</span><span class="note">from ${plural(s.n, "trade")}</span></div>
      <p class="note">Won ${s.win_rate}%, against ${s.rest_win_rate}% on your other trades. Without its biggest trade: ${inr(s.without_top)}.</p>
      <p class="note">${esc(s.recent.text)}</p>
      <button class="linkbtn" data-group="${groupLists.length - 1}">See these trades</button></div>`;
  };
  const side = (title, list) => `<article class="card"><h3>${title}</h3>${list.length ? list.map(item).join("") : `<p class="note mt-1">Nothing stands out clearly yet.</p>`}</article>`;
  $("playbookCards").innerHTML = few
    ? `<div class="card empty" style="grid-column:1/-1">The playbook needs at least ${2 * p.min} trades to compare one kind with the rest. You have ${p.trades}.</div>`
    : side("Where you've done better", p.stronger) + side("Where you've done worse", p.weaker);
  $("playbookNote").textContent = few ? "" : `Checked ${plural(p.checked, "condition")}, so some could stand out by chance. Each one listed has at least ${p.min} trades and isn't mostly one big trade. The same trade can count in more than one.`;
}

/* ---------- Pre-trade check ----------
   Looks up your own record for one kind of trade. It has its own click handler because its trades
   arrive after the page is drawn. */
let ck = null, ckSeq = 0;
const ckTimeOk = x => x >= "09:15" && x <= "15:30";
function openCheck() {
  const now = new Date(), hm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  const ix = report.indices, keep = ck && ix.includes(ck.index);
  ck = { index: keep ? ck.index : ix[0], type: null, expiry: null, time: ckTimeOk(hm) ? hm : "09:15", out: null };
  const seg = (name, label, opts) => `<div><span class="lbl" id="ck-${name}">${label}</span><div class="seg" role="group" aria-labelledby="ck-${name}">${opts.map(([v, t]) => `<button type="button" data-ck="${name}" data-val="${esc(v)}">${esc(t)}</button>`).join("")}</div></div>`;
  $("checkDlg").innerHTML = `<div class="dlg-head"><h2 id="checkTitle">Check a trade</h2>${closeBtn}</div>` + (ix.length ? `
    <p class="note">Your own record for this kind of trade${report.source === "sample" ? ", using the made-up sample trades" : ""}. It doesn't say whether to take one.</p>
    <div class="ck-form">
      ${ix.length <= 2 ? seg("index", "Trading", ix.map(x => [x, x])) : `<label><span class="lbl">Trading</span><select class="field" id="ckIndex">${ix.map(x => `<option ${x === ck.index ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>`}
      ${seg("type", "Call or put", [["Calls", "Call"], ["Puts", "Put"]])}
      <label><span class="lbl">Entry time</span><input type="time" class="field" id="ckTime" min="09:15" max="15:30" value="${ck.time}"></label>
      ${seg("expiry", "Expires today?", [["yes", "Yes"], ["no", "No"]])}
    </div><div class="ck-out" id="ckOut" aria-live="polite"></div>` : `<p class="mt-1">There are no option trades in this data yet, so there's no record to check. Add a tradebook first.</p>`);
  $("checkDlg").showModal();
  if (ix.length) { drawCheck(); $("checkDlg").querySelector('[data-ck="type"]').focus({ preventScroll: true }); }
}
function drawCheck() {
  const val = { index: ck.index, type: ck.type, expiry: ck.expiry === null ? null : ck.expiry ? "yes" : "no" };
  $("checkDlg").querySelectorAll("[data-ck]").forEach(b => { const on = val[b.dataset.ck] === b.dataset.val; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
  runCheck();
}
async function runCheck() {
  const seq = ++ckSeq, box = $("ckOut"), need = [];
  if (!ck.type) need.push("call or put");
  if (!ckTimeOk(ck.time)) need.push("a time from 09:15 to 15:30");
  if (ck.expiry === null) need.push("whether it expires today");
  if (need.length) { ck.out = null; box.innerHTML = `<p class="note">Pick ${need.length > 1 ? need.slice(0, -1).join(", ") + " and " + need[need.length - 1] : need[0]}.</p>`; return; }
  const c = await post("/api/check", { index: ck.index, type: ck.type, time: ck.time, expiry: ck.expiry });
  if (!c || seq !== ckSeq) return;     // a newer pick is already on its way
  ck.out = c;
  const r = c.result, exact = c.ladder[0].n;
  const rem = c.reminders.map(x => `<p class="ck-rem"><span class="badge flag">Your plan</span>${esc(x)}</p>`).join("");
  const steps = `<ul class="ck-steps" aria-label="How many of your trades match">${c.ladder.map((s, i) => `<li class="${i === c.used ? "used" : ""}"><span>${s.name}${i === c.used ? ", used here" : ""}</span><span>${plural(s.n, "trade")}</span></li>`).join("")}</ul>`;
  box.innerHTML = rem + (r ? `
    <h3>${esc(r.label)}</h3>
    <div class="habit-num"><span class="amount-l ${cls(r.net)}">${inr(r.net)}</span><span class="note">from ${plural(r.n, "trade")}, ${r.win_rate}% won, <span class="nw">${inr(r.avg)}</span> on average</span></div>
    <p>${esc(r.text)}</p>
    ${r.text.includes("without it") ? "" : `<p class="note">${r.driven ? `Most of this result is one trade. Without it: <b>${inr(r.without_top)}</b>.` : `Without its biggest trade: ${inr(r.without_top)}.`}</p>`}
    ${c.used ? `<p class="note mt-1">${exact ? `Only ${plural(exact, "trade")} ${exact === 1 ? "matches" : "match"}` : "None of your trades match"} all four, so this uses a wider group.</p>` : ""}
    ${steps}<div class="btns" style="margin-top:14px"><button type="button" class="btn ghost" id="ckSee">See these trades</button></div>` : `
    <h3>Too few to judge</h3><p>You've made ${plural(c.ladder[2].n, "trade")} at this time of day ${c.pick.expiry ? "on expiry day" : "outside expiry day"}, even counting every index and both calls and puts. It takes 10 to say anything useful.</p>${steps}`);
}
$("checkBtn").onclick = () => { if (report) openCheck(); };
$("checkDlg").addEventListener("click", e => {
  const b = e.target.closest("[data-ck]");
  if (b) { ck[b.dataset.ck] = b.dataset.ck === "expiry" ? b.dataset.val === "yes" : b.dataset.val; drawCheck(); }
  else if (e.target.id === "ckSee") { const r = ck.out.result; $("checkDlg").close(); showTrades({ ids: new Set(r.trade_ids), idsTitle: r.label }); }
});
$("checkDlg").addEventListener("change", e => {
  if (e.target.id === "ckTime") ck.time = e.target.value; else if (e.target.id === "ckIndex") ck.index = e.target.value; else return;
  drawCheck();
});

/* ---------- One-minute tagging ----------
   Shows one trade at a time and saves as soon as it has a setup and a mood. The queue from the app
   leaves out the result; it's looked up and shown only after the trade is tagged. */
let tq = null;
const tradeByKey = k => report.trades.find(t => t.note_key === k);
const tagState = k => { const t = tradeByKey(k); return { key: k, setup: t.setup, mood: t.mood, skipped: !!t.skipped }; };
function renderTagOlder(r) {
  const old = r.tagging.older.length;
  $("tagOlder").hidden = !old;
  $("tagOlder").innerHTML = `${plural(old, "older trade")} ${old === 1 ? "has" : "have"} no setup or mood. <button class="linkbtn" data-tag-open="older">Tag ${old === 1 ? "it" : "them one at a time"}</button>`;
}
function openTagging(mode) {
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  tq = { mode, total: report.tagging[mode].length, tagged: 0, skipped: 0, past: [], setup: null, mood: null, busy: false };
  drawTagging(); $("tagDlg").showModal(); focusTagging();
}
function focusTagging() { const b = $("tagDlg").querySelector("[data-tq-setup]:not([aria-pressed='true']), [data-tq-mood]") || $("tagDlg").querySelector("[data-tag-open],[data-close]"); if (b) b.focus({ preventScroll: true }); }
function drawTagging() {
  const c = report.tagging[tq.mode][0], done = tq.tagged + tq.skipped, last = tq.past[tq.past.length - 1];
  const head = `<div class="dlg-head"><h2 id="tagTitle">Tag your trades</h2>${closeBtn}</div>`;
  const lastLine = last ? `<span class="tq-last" aria-live="polite">${last.html}</span><button type="button" class="linkbtn" id="tqUndo">Undo</button>` : `<span class="tq-last"></span>`;
  if (!c) {
    const older = tq.mode === "recent" ? report.tagging.older.length : 0, sk = report.tagging.skipped.length;
    $("tagDlg").innerHTML = `${head}<p class="tq-name" style="margin-top:14px">All done</p>
      <p class="tq-facts">${plural(tq.tagged, "trade")} tagged${tq.skipped ? `, ${tq.skipped} skipped` : ""}. A setup or mood needs 10 trades before its results mean much.</p>
      <div class="btns" style="margin-top:16px"><button type="button" class="btn" data-close>Close</button>${older ? `<button type="button" class="btn ghost" data-tag-open="older">Tag older trades (${older})</button>` : ""}${sk ? `<button type="button" class="btn ghost" id="tqBack">Bring back skipped (${sk})</button>` : ""}</div>
      <div class="tq-foot">${lastLine}</div>`;
    return;
  }
  const setup = tq.setup || c.setup, mood = tq.mood || c.mood;
  const names = [...report.settings.setups]; if (c.setup && !names.includes(c.setup)) names.push(c.setup);
  const hint = i => i < 9 ? `<kbd aria-hidden="true">${i + 1}</kbd>` : "", dis = tq.busy ? "disabled" : "";
  const badges = [`<span class="badge">Trade ${c.nth} of the day</span>`, c.expiry_day ? `<span class="badge">Expires that day</span>` : "", c.parts > 1 ? `<span class="badge">Closed in ${c.parts} parts, tagged together</span>` : ""].join("");
  $("tagDlg").innerHTML = `${head}
    <div class="tq-prog"><div class="meter" role="meter" aria-label="Trades done" aria-valuemin="0" aria-valuemax="${tq.total}" aria-valuenow="${done}"><div style="animation:none;width:${100 * done / Math.max(1, tq.total)}%"></div></div><span class="note tnum">${Math.min(done + 1, tq.total)} of ${tq.total}</span></div>
    <p class="tq-name">${esc(c.name)}</p>
    <p class="tq-facts">${c.direction === "LONG" ? "Bought" : "Sold"} ${c.qty} at ${price(c.avg_entry)}, ${fmtDate(c.entry)}${c.time_known ? " " + fmtTime(c.entry) : ""}</p>
    <div class="badges">${badges}</div>
    <p class="mt-1">${chartLink(c.ids[0])}</p>
    <p class="tq-q" id="tqQ1">What was the setup?</p>
    <div class="tq-opts" role="group" aria-labelledby="tqQ1">${names.map((x, i) => `<button type="button" data-tq-setup="${esc(x)}" aria-pressed="${setup === x}" ${dis}>${setup ? "" : hint(i)}${esc(x)}</button>`).join("")}</div>
    <p class="tq-q" id="tqQ2">How were you feeling?</p>
    <div class="tq-opts" role="group" aria-labelledby="tqQ2">${Object.entries(report.moods).map(([k, v], i) => `<button type="button" data-tq-mood="${k}" aria-pressed="${mood === k}" ${dis}>${setup ? hint(i) : ""}${esc(v)}</button>`).join("")}<button type="button" class="plain" data-tq-mood="" ${dis || (setup ? "" : `disabled title="Pick a setup first"`)}>Don't remember</button></div>
    <div class="tq-foot">${lastLine}<button type="button" class="btn ghost" id="tqSkip" ${dis}>Skip trade</button></div>`;
}
async function saveTagging(items, past) {
  if (tq.busy) return; tq.busy = true;
  $("tagDlg").querySelectorAll("button:not([data-close])").forEach(b => b.disabled = true);
  const r = await post("/api/tags/quick", { items });
  tq.busy = false; if (!r) return;               // the error is shown on the page, and nothing was saved
  render(r); tq.setup = tq.mood = null;
  if (past) tq.past.push(past);
  drawTagging(); focusTagging();
}
function finishTag(setup, mood) {
  const c = report.tagging[tq.mode][0], net = c.ids.reduce((a, id) => a + (report.trades.find(t => t.id === id) || { net: 0 }).net, 0);
  tq.tagged++;
  const html = `${esc(c.name)}: <b class="${cls(net)}">${inr(net)}</b>. Saved as ${esc(setup)}, ${mood ? esc(report.moods[mood].replace(/^[A-Z](?=[a-z])/, x => x.toLowerCase())) : "mood not recorded"}.`;
  // "Don't remember" keeps the setup and stops asking about the mood
  saveTagging(c.keys.map(k => ({ key: k, setup, mood: mood || null, skipped: !mood })), { before: c.keys.map(tagState), kind: "tagged", html });
}
$("tagDlg").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || b.disabled || !tq) return;
  const c = report.tagging[tq.mode][0], d = b.dataset;
  if ("tqSetup" in d) { tq.setup = d.tqSetup; const m = tq.mood || c.mood; if (m) finishTag(tq.setup, m); else { drawTagging(); const n = $("tagDlg").querySelector("[data-tq-mood]"); if (n) n.focus({ preventScroll: true }); } }
  else if ("tqMood" in d) { const s = tq.setup || c.setup; if (s) finishTag(s, d.tqMood); else if (d.tqMood) { tq.mood = d.tqMood; drawTagging(); focusTagging(); } }
  else if (b.id === "tqSkip") { tq.skipped++; saveTagging(c.keys.map(k => ({ ...tagState(k), skipped: true })), { before: c.keys.map(tagState), kind: "skipped", html: `${esc(c.name)}: skipped.` }); }
  else if (b.id === "tqUndo") { const p = tq.past.pop(); tq[p.kind]--; saveTagging(p.before); }
  else if (b.id === "tqBack") { const n = report.tagging.skipped.flatMap(x => x.keys); saveTagging(n.map(k => ({ ...tagState(k), skipped: false }))).then(() => { if (report.tagging.recent.length) tq.mode = "recent"; else if (report.tagging.older.length) tq.mode = "older"; tq.total = report.tagging[tq.mode].length; tq.tagged = tq.skipped = 0; tq.past = []; drawTagging(); focusTagging(); }); }
});
$("tagDlg").addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey || !/^[1-9]$/.test(e.key) || !tq || tq.busy) return;
  const c = report.tagging[tq.mode][0]; if (!c) return;
  const b = $("tagDlg").querySelectorAll(tq.setup || c.setup ? "[data-tq-mood]:not(.plain)" : "[data-tq-setup]")[+e.key - 1];
  if (b) { e.preventDefault(); b.click(); }
});

/* ---------- After-market review ----------
   Three steps for one trading day: add the files, tag the trades, then see which rules held and one
   thing to work on. The day's result is shown only on the last step, so it can't sway the tags. */
let rv = null;
const rvDay = () => report.reviews.find(x => x.date === rv.date);
const rvTodo = date => [...report.tagging.recent, ...report.tagging.older].filter(c => c.in_date === date).sort((a, b) => a.entry < b.entry ? -1 : a.entry > b.entry ? 1 : a.ids[0] - b.ids[0]);
const RV_BADGE = { kept: ["good", "Kept"], broken: ["flag", "Broken"], not_tested: ["", "Not tested"], unknown: ["", "Can't tell"] };
function openReview(date, step) {
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  const last = report.reviews[report.reviews.length - 1];
  rv = { step: 1, date: null, msg: "", bad: "", busy: false };
  if (last) rvPick(report.reviews.some(x => x.date === date) ? date : last.date);
  if (step || !last) rv.step = step || 1;
  drawReview(); $("reviewDlg").showModal(); rvFocus();
}
function rvPick(date) {   // a day with trades to tag starts there, so its result stays hidden until you've answered
  rv.date = date; rv.tags = {}; rv.all = { setup: "", mood: "" }; rv.step = rvTodo(date).length ? 2 : 3;
}
function rvFocus() { $("reviewDlg").scrollTop = 0; $("rvTitle").focus({ preventScroll: true }); }
function rvStep(n) { rv.step = n; drawReview(); rvFocus(); }
const rvPicked = c => { const t = rv.tags[c.ids[0]] || {}; return { setup: t.setup ?? (c.setup || rv.all.setup), mood: t.mood ?? (c.mood || rv.all.mood) }; };
const rvChips = (kind, title, opts, on) => `<p class="tq-q" id="rvQ${kind}">${title}</p><div class="tq-opts" role="group" aria-labelledby="rvQ${kind}">${opts.map(([v, l]) => `<button type="button" class="${v === "none" ? "plain" : ""}" data-rv-all="${kind}" data-val="${esc(v)}" aria-pressed="${on === v}">${esc(l)}</button>`).join("")}</div>`;
function drawReview() {
  const n = report.reviews.length, i = report.reviews.findIndex(x => x.date === rv.date);
  const steps = ["Files", "Tag", "Result"].map((l, k) => `<li><button type="button" data-rv-step="${k + 1}" class="${k + 1 < rv.step ? "done" : ""}" ${k + 1 === rv.step ? `aria-current="step"` : ""} ${k && !n ? "disabled" : ""}>${k + 1}. ${l}</button></li>`).join("");
  const arrow = (d, l, icon) => `<button type="button" class="btn ghost icon-only" data-rv-date="${d || ""}" aria-label="${l}" ${d ? "" : "disabled"}><svg class="icon" aria-hidden="true"><use href="#${icon}"/></svg></button>`;
  const day = rv.step > 1 ? `<div class="rv-day"><h3>${fmtLong(rv.date)}</h3><div class="btns">${arrow((report.reviews[i - 1] || {}).date, "Previous trading day", "i-left")}${arrow((report.reviews[i + 1] || {}).date, "Next trading day", "i-right")}</div></div>` : "";
  $("reviewDlg").innerHTML = `<div class="dlg-head"><h2 id="rvTitle" tabindex="-1">After-market review</h2>${closeBtn}</div><ol class="rv-steps">${steps}</ol>${day}` + [rvFiles, rvTag, rvResult][rv.step - 1]();
}
function rvFiles() {
  return `<p class="sub">Add today's tradebook and your ledger together. The app works out which is which, and skips trades it already has.</p>
    <button type="button" class="drop" data-pick-files><b>Choose files, or drop them here</b><span class="note">Excel or CSV from your broker. The ledger is optional: it makes the charges exact.</span></button>
    <div class="msg ok" id="rvMsg" role="status" ${rv.msg ? "" : "hidden"}>${esc(rv.msg)}</div>
    <div class="msg err" id="rvBad" role="alert" ${rv.bad ? "" : "hidden"}>${esc(rv.bad)}</div>
    ${rv.date ? `<div class="rv-foot"><span class="note">${report.source === "sample" ? "Made-up sample trades until you add a file." : ""}</span><button type="button" class="btn ${rv.msg ? "" : "ghost"}" data-rv-date="${rv.date}">Continue with ${fmtDate(rv.date)}</button></div>` : ""}`;
}
function rvTag() {
  const list = rvTodo(rv.date), names = [...report.settings.setups];
  if (!list.length) return `<p class="sub">Every trade you opened this day is tagged.</p><div class="rv-foot"><span></span><button type="button" class="btn" data-rv-step="3">See the day</button></div>`;
  list.forEach(c => { if (c.setup && !names.includes(c.setup)) names.push(c.setup); });
  const setups = names.map(x => [x, x]), moods = [...Object.entries(report.moods), ["none", "Don't remember"]], one = list.length === 1;
  const now = one ? rvPicked(list[0]) : rv.all;
  const facts = c => `<b>${esc(c.name)}</b><span class="note">${c.direction === "LONG" ? "Bought" : "Sold"} ${c.qty} at ${price(c.avg_entry)}${c.time_known ? ", " + fmtTime(c.entry) : ""}${c.expiry_day ? ", expired that day" : ""}${c.parts > 1 ? `, closed in ${c.parts} parts` : ""}</span>${chartLink(c.ids[0])}`;
  const pick = (c, k, opts, empty) => `<select class="field" data-rv-one="${k}" data-id="${c.ids[0]}" aria-label="${empty} for ${esc(c.name)}${c.time_known ? " at " + fmtTime(c.entry) : ""}"><option value="">${empty}</option>${opts.map(([v, l]) => `<option value="${esc(v)}" ${rvPicked(c)[k] === v ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  return `<p class="sub">${one ? "One trade to tag." : `${list.length} trades to tag. Pick what fits most of them, then change any that were different in the list below.`} The day's result comes next, so it can't sway your answers.</p>
    ${one ? `<div class="rv-solo" style="margin-top:14px">${facts(list[0])}</div>` : ""}
    ${rvChips("setup", one ? "What was the setup?" : "Setup for all of them", setups, now.setup)}
    ${rvChips("mood", one ? "How were you feeling?" : "Mood for all of them", moods, now.mood)}
    ${one ? "" : `<div style="margin-top:20px">${list.map(c => `<div class="rv-row"><div>${facts(c)}</div>${pick(c, "setup", setups, "Setup")}${pick(c, "mood", moods, "Mood")}</div>`).join("")}</div>`}
    <div class="rv-foot"><button type="button" class="linkbtn" data-rv-step="3">Skip tagging</button><button type="button" class="btn" id="rvSave">Save and see the day</button></div>`;
}
function rvResult() {
  const d = report.days.find(x => x.date === rv.date), v = rvDay(), t = v.one_thing, C = report.commitments, left = rvTodo(rv.date).length;
  const A = report.source !== "sample" && C && C.active, inWeek = A && A.week_start <= rv.date && rv.date <= A.week_end;
  const canCommit = t && t.commitment && report.source !== "sample" && C && !C.active;
  const cost = v.broke.count ? `<p class="mt-1">${plural(v.broke.count, "trade")} broke a rule, netting <b class="${cls(v.broke.net)}">${inr(v.broke.net)}</b>.${v.broke.others ? ` Your other ${plural(v.broke.others, "trade")} netted <b class="${cls(v.broke.others_net)}">${inr(v.broke.others_net)}</b>.` : ""}</p>` : "";
  const openBroke = v.broke.open ? `<p class="mt-1">${plural(v.broke.open, "trade")} that broke a rule ${v.broke.open === 1 ? "is" : "are"} still open, so there's no result yet.</p>` : "";
  return `<div class="amount-l ${cls(d.pnl)}">${inr(d.pnl)}</div>
    <p class="note">${d.trades_closed ? `After ${inr(d.charges, false)} in charges (${d.charges_exact ? "exact" : "estimated"}). ${plural(d.trades_closed, "trade")} closed, won ${pct(d.win_rate)}.` : "No trades closed this day, so there's no result yet."} <button type="button" class="linkbtn" data-day="${rv.date}">See the trades</button>${report.replays[rv.date].events.length ? ` · <button type="button" class="linkbtn" data-replay="${rv.date}">Replay the day</button>` : ""}</p>
    ${left ? `<p class="note mt-1">${plural(left, "trade")} still ${left === 1 ? "needs" : "need"} a setup or mood. <button type="button" class="linkbtn" data-rv-step="2">Tag ${left === 1 ? "it" : "them"}</button></p>` : ""}
    ${t ? `<div class="rv-one"><p class="kicker">One thing for your next trading day</p><h3>${esc(t.title)}</h3><p>${esc(t.why)}</p>
      ${t.history ? `<p class="note">${esc(t.history.text)}${CONF[t.history.conf] ? ` ${CONF[t.history.conf]}.` : ""}</p>` : ""}
      ${canCommit ? `<button type="button" class="btn ghost" style="margin-top:12px" id="rvCommit">Make it a commitment</button>` : ""}</div>` : ""}
    <h3 style="margin:18px 0 8px">Your rules</h3>
    ${v.rules.map(r => `<div class="rv-rule"><b>${esc(r.name)}</b><span class="badge ${RV_BADGE[r.status][0]}">${RV_BADGE[r.status][1]}</span><span class="note">${esc(r.text)}</span></div>`).join("")}
    ${cost}${openBroke}
    ${entriesOn(rv.date).length ? `<h3 class="like-sub">How trades like these had gone</h3><p class="note" style="margin-bottom:10px">Your record just before each trade. It describes the past and can't say how the next one goes.</p>
      ${entriesOn(rv.date).map(x => `<div class="like-trade"><div><b>${entryName(x.t)}${x.t.time_known ? ` <span class="note nw">${fmtTime(x.t.entry)}</span>` : ""}</b><span class="nw"><span class="note">This one</span> <b class="tnum ${cls(x.net)}">${inr(x.net)}</b></span></div>${likeThis(report.similar.entries[x.t.id], x.t.id, true)}</div>`).join("")}` : ""}
    ${v.before ? `<p class="note mt-1">After ${fmtDate(v.before.date)}, the one thing was: ${esc(v.before.title.replace(/^[A-Z]/, x => x.toLowerCase()))}. This day: <b>${{ kept: "kept", broken: "broken again", not_tested: "not tested", unknown: "can't tell" }[v.before.status]}</b>.</p>` : ""}
    ${inWeek ? `<p class="note mt-1">This week's commitment: ${esc(A.text)}. <span class="badge ${(COMMIT_BADGE[A.status] || [""])[0]}">${(COMMIT_BADGE[A.status] || ["", A.status])[1]}</span></p>` : ""}
    <div class="rv-foot"><span class="note">${v.reviewed ? "You've reviewed this day." : ""}</span>${v.reviewed ? `<button type="button" class="btn" data-close>Close</button>` : `<button type="button" class="btn" id="rvDone">Finish review</button>`}</div>`;
}
async function rvSave() {
  if (rv.busy) return;
  const list = rvTodo(rv.date), items = [];
  for (const c of list) {
    const p = rvPicked(c), none = p.mood === "none", setup = p.setup || null, mood = none ? null : p.mood || null;
    if (!setup && !mood) continue;                        // left blank: it stays on your list to tag later
    // "Don't remember" keeps the setup and stops asking about the mood
    c.keys.forEach(k => items.push({ key: k, setup, mood, skipped: none && !!setup }));
  }
  if (!items.length) { toast("Pick a setup or a mood first, or skip tagging."); return; }
  rv.busy = true; $("rvSave").disabled = true;
  const r = await post("/api/tags/quick", { items });
  rv.busy = false; if (!r) return;                        // the error is shown on the page, and nothing was saved
  render(r); rv.tags = {}; rv.all = { setup: "", mood: "" };
  const left = rvTodo(rv.date).length;
  toast(left ? `Saved. ${plural(left, "trade")} left for later.` : "Saved.");
  rvStep(3);
}
$("reviewDlg").addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b || b.disabled || !rv) return;
  const d = b.dataset;
  if (d.rvStep) rvStep(+d.rvStep);
  else if (d.rvDate) { rvPick(d.rvDate); drawReview(); rvFocus(); }
  else if (d.rvAll) {
    const list = rvTodo(rv.date), k = d.rvAll, only = list.length === 1 && (rv.tags[list[0].ids[0]] = rv.tags[list[0].ids[0]] || {});
    const v = (only ? rvPicked(list[0])[k] : rv.all[k]) === d.val ? "" : d.val;   // tapping it again clears it
    if (only) only[k] = v; else rv.all[k] = v;
    $("reviewDlg").querySelectorAll(`[data-rv-all="${k}"]`).forEach(x => x.setAttribute("aria-pressed", x.dataset.val === v));
    $("reviewDlg").querySelectorAll(`[data-rv-one="${k}"]`).forEach(s => { s.value = rvPicked(list.find(c => c.ids[0] === +s.dataset.id))[k]; });
  }
  else if (b.id === "rvSave") rvSave();
  else if (b.id === "rvDone") {
    b.disabled = true; const r = await post("/api/review/done", { date: rv.date });
    if (r) { render(r); $("reviewDlg").close(); toast(`Review of ${fmtDate(rv.date)} finished.`); }
  }
  else if (b.id === "rvCommit") { const t = rvDay().one_thing; $("reviewDlg").close(); go("commitSec"); showCommitForm(t.commitment.kind, t.commitment.params, "", true); }
});
$("reviewDlg").addEventListener("change", e => {
  const s = e.target.closest("[data-rv-one]"); if (!s) return;
  (rv.tags[s.dataset.id] = rv.tags[s.dataset.id] || {})[s.dataset.rvOne] = s.value;   // your own choice stays when "all of them" changes
});
$("panel").addEventListener("close", () => { if ($("reviewDlg").open) drawReview(); });   // a trade opened from the review may have changed

/* ---------- Trade replay ----------
   One day in the order it happened. Nothing ahead of the current step is drawn, not even the scale of
   the chart, so the ending can't be guessed. The steps themselves are worked out in replay.py. */
let rp = { date: null, i: 0, timer: null };
const rpDay = () => report.replays[rp.date];
const rpDates = () => report.days.map(d => d.date).filter(d => report.replays[d] && report.replays[d].events.length);
const rpMin = t => +t.slice(0, 2) * 60 + +t.slice(3);
function rpStop() { clearInterval(rp.timer); rp.timer = null; }
function rpChart(evs) {
  const seen = evs.filter(e => e.kind === "close"), W = Math.max(240, ($("replayDlg").clientWidth || 340) - 44), H = 120, T = 14, B = 20;
  const from = Math.min(555, ...evs.map(e => rpMin(e.time))), to = Math.max(930, ...evs.map(e => rpMin(e.time)));   // 9:15 to 15:30
  const vals = [0, ...seen.map(e => e.booked)], hi = Math.max(...vals), lo = Math.min(...vals), pad = hi - lo ? 0 : 1;
  const x = m => 6 + (W - 12) * (m - from) / (to - from), y = v => T + (hi + pad - v) / (hi - lo + 2 * pad) * (H - T - B);
  const now = evs[evs.length - 1]; let d = `M${x(from)} ${y(0)}`;
  seen.forEach(e => d += `H${x(rpMin(e.time)).toFixed(1)}V${y(e.booked).toFixed(1)}`); d += `H${x(rpMin(now.time)).toFixed(1)}`;
  const dots = evs.filter(e => e.kind === "open").map(e => `<circle cx="${x(rpMin(e.time)).toFixed(1)}" cy="${y(e.booked).toFixed(1)}" r="4.5" fill="var(${e.broke.length ? "--flag" : "--accent"})" stroke="var(--surface)" stroke-width="2"/>`).join("");
  const clock = m => `${Math.floor(m / 60)}:${String(m % 60).padStart(2, "0")}`;
  return `<div class="rp-chart"><svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Booked result up to ${now.time}: ${inr(now.booked)}">
    <line x1="6" x2="${W - 6}" y1="${y(0)}" y2="${y(0)}" stroke="var(--muted)" stroke-opacity=".5"/>
    <path d="${d}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round"/>${dots}
    <text x="6" y="${H - 3}">${clock(from)}</text><text x="${W - 6}" y="${H - 3}" text-anchor="end">${clock(to)}</text></svg>
    <p class="note">Booked result so far. Each dot is a trade you opened${evs.some(e => e.broke.length) ? "; amber broke a rule" : ""}.</p></div>`;
}
const rpWhat = e => e.kind === "open" ? `${e.long ? "Bought" : "Sold"} ${e.qty} at ${price(e.price)}` : e.expired ? "Expired" : `${e.long ? "Sold" : "Bought back"} ${e.qty} at ${price(e.price)}`;
function rpCard(e) {
  const [a, b] = e.nth || [], odd = e.trade_ids.some(id => oddTime({ id }).some(o => o.when === (e.kind === "open" ? "entry" : "exit")));
  return `<div class="rp-card ${e.broke.length ? "broke" : ""}"><p class="note">${e.kind === "open" ? `${e.time}, opened. ${a === b ? `Trade ${a}` : `Trades ${a} to ${b}`} of the day` : `${e.time}, closed`}</p>
    <h3>${esc(e.name)}</h3><p>${rpWhat(e)}${e.opened ? `. You opened it on ${fmtDate(e.opened)}` : ""}.</p>
    ${e.kind === "close" ? `<p><b class="${cls(e.net)}">${inr(e.net)}</b> after charges.</p>` : ""}
    ${e.broke.map(t => `<p><b>Broke a rule.</b> ${esc(t)}</p>`).join("")}${e.notes.map(t => `<p>${esc(t)}</p>`).join("")}
    ${e.kind === "open" && e.trade_ids.length && tradeById(e.trade_ids[0]).chart ? `<p>${chartLink(e.trade_ids[0])}</p>` : ""}
    ${odd ? `<p class="note">Your broker's file has this time, after the 15:30 close.</p>` : ""}</div>`;
}
function drawReplay() {
  const p = rpDay(), all = rp.i >= p.events.length, evs = p.events.slice(0, rp.i + 1), now = evs[evs.length - 1], dates = rpDates(), at = dates.indexOf(rp.date);
  const arrow = (d, l, icon) => `<button type="button" class="btn ghost icon-only" data-rp-date="${d || ""}" aria-label="${l}" ${d ? "" : "disabled"}><svg class="icon" aria-hidden="true"><use href="#${icon}"/></svg></button>`;
  const past = (all ? evs : evs.slice(0, -1)).map((e, i) => `<button type="button" data-rp-step="${i}"><span class="note">${e.time}</span><span class="n">${e.kind === "open" ? "Opened" : "Closed"} ${esc(e.name)}${e.broke.length ? ` <span class="badge flag">Broke a rule</span>` : ""}</span>${e.kind === "close" ? `<b class="${cls(e.net)}">${inr(e.net)}</b>` : "<span></span>"}</button>`).reverse().join("");
  $("replayDlg").innerHTML = `<div class="dlg-head"><h2 id="rpTitle" tabindex="-1">Trade replay</h2>${closeBtn}</div>
    <div class="rv-day" style="margin-top:12px"><h3>${fmtLong(rp.date)}</h3><div class="btns">${arrow(dates[at - 1], "Previous trading day", "i-left")}${arrow(dates[at + 1], "Next trading day", "i-right")}</div></div>
    <p class="note">${report.source === "sample" ? "Made-up sample trades. " : ""}You see only what you knew at each moment. There are no market prices in your file, so it can't show how an open trade was doing.</p>
    <div class="rp-now"><span class="amount-l ${cls(now.booked)}">${inr(now.booked)}</span><span class="note">${all ? "Booked by the end of the day" : `Booked by ${now.time}, ${now.open_now ? `${now.open_now} open` : "nothing open"}`}</span></div>
    ${rpChart(evs)}
    <div aria-live="polite">${all ? `<div class="rp-card"><p class="note">Looking back</p>${p.look_back.map(t => `<p>${esc(t)}</p>`).join("")}<p style="margin-top:12px"><button type="button" class="linkbtn" data-review="${rp.date}">Review this day</button></p></div>` : rpCard(now)}</div>
    ${past ? `<div class="rp-past">${past}</div>` : ""}
    <div class="rv-foot rp-foot"><button type="button" class="btn ghost" id="rpBack" ${rp.i ? "" : "disabled"}>Back</button>${all ? `<button type="button" class="btn" id="rpAgain">Start again</button>` : `<button type="button" class="btn" id="rpNext">Next</button><button type="button" class="btn ghost" id="rpPlay">${rp.timer ? "Pause" : "Play"}</button>`}<span class="note">${all ? "End of the day" : `Step ${rp.i + 1} of ${p.events.length}`}</span></div>`;
}
function rpGo(i, focus) {
  rp.i = Math.max(0, Math.min(rpDay().events.length, i)); if (rp.i === rpDay().events.length) rpStop();
  drawReplay(); if (focus) { const b = $(focus); (b && !b.disabled ? b : $("rpNext") || $("rpAgain")).focus({ preventScroll: true }); }
}
function openReplay(date) {
  if (!report || !report.replays[date]) return;
  if (!report.replays[date].events.length) { toast(report.replays[date].why); return; }
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  rpStop(); rp = { date, i: 0, timer: null };
  $("replayDlg").showModal(); drawReplay(); $("replayDlg").scrollTop = 0; $("rpTitle").focus({ preventScroll: true });
}
$("replayDlg").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || b.disabled) return;
  if (b.dataset.rpDate) { rpStop(); rp = { date: b.dataset.rpDate, i: 0, timer: null }; drawReplay(); $("replayDlg").scrollTop = 0; $("rpTitle").focus({ preventScroll: true }); }
  else if (b.dataset.rpStep) { rpStop(); rpGo(+b.dataset.rpStep, "rpNext"); $("replayDlg").scrollTop = 0; }
  else if (b.id === "rpNext") { rpStop(); rpGo(rp.i + 1, "rpNext"); }
  else if (b.id === "rpBack") { rpStop(); rpGo(rp.i - 1, "rpBack"); }
  else if (b.id === "rpAgain") rpGo(0, "rpNext");
  else if (b.id === "rpPlay") { if (rp.timer) rpStop(); else rp.timer = setInterval(() => rpGo(rp.i + 1, "rpPlay"), 2600); drawReplay(); $("rpPlay").focus({ preventScroll: true }); }
});
$("replayDlg").addEventListener("keydown", e => {
  if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
  e.preventDefault(); rpStop(); rpGo(rp.i + (e.key === "ArrowRight" ? 1 : -1), e.key === "ArrowRight" ? "rpNext" : "rpBack");
});
$("replayDlg").addEventListener("close", rpStop);

/* ---------- Chart pictures ----------
   One picture per entry, added by you. The page shrinks it and redraws it as a plain JPEG before saving,
   which also drops hidden details such as where a photo was taken. Pictures are fetched only when shown. */
const chartCache = new Map();   // pictures already fetched, by the trade's chart value (it changes when replaced)
let chartFor = null;            // the trade the file window was opened for
const tradeById = id => report.trades.find(t => t.id === id);
const chartLink = id => { const t = tradeById(id); return `<button type="button" class="linkbtn chart-link" data-chart-${t.chart ? "open" : "pick"}="${id}">${t.chart ? "See your chart" : "Add your chart"}</button>`; };
function chartBox(t) {
  if (!t.chart) return `<div id="chartBox" data-id="${t.id}"><button type="button" class="drop slim" data-chart-pick="${t.id}"><b>Add a picture of the chart</b><span class="note">What you were looking at when you took it. Choose a screenshot<span class="can-paste">, or paste or drop it here</span>.</span></button></div>`;
  return `<div class="notebox chartbox" id="chartBox" data-id="${t.id}"><h3>Your chart</h3>
    <button type="button" class="chart-thumb" data-chart-open="${t.id}" aria-label="See your chart larger"><img alt="" hidden></button>
    <div class="chart-acts"><button type="button" class="linkbtn" data-chart-pick="${t.id}">Replace</button><button type="button" class="linkbtn" data-chart-remove="${t.id}">Remove</button><span class="note">Saved in this browser only.</span></div></div>`;
}
async function chartImage(ref) {
  if (!chartCache.has(ref)) {
    const r = await post("/api/picture", { chart: ref }); if (!r) return null;
    if (chartCache.size >= 8) chartCache.delete(chartCache.keys().next().value);
    chartCache.set(ref, r.image);
  }
  return chartCache.get(ref);
}
async function fillChart() {
  const box = $("chartBox"), img = box && box.querySelector("img"), t = img && tradeById(+box.dataset.id); if (!t || !t.chart) return;
  const src = await chartImage(t.chart); if (src) { img.src = src; img.hidden = false; }
}
async function shrinkChart(file) {
  const pic = await createImageBitmap(file); let blob;
  for (const [pixels, quality] of [[2.6e6, .88], [2.6e6, .72], [1.4e6, .6]]) {   // smaller only if it's still a big file
    const k = Math.min(1, Math.sqrt(pixels / (pic.width * pic.height))), c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(pic.width * k)); c.height = Math.max(1, Math.round(pic.height * k));
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.imageSmoothingQuality = "high"; g.drawImage(pic, 0, 0, c.width, c.height);
    blob = await new Promise(done => c.toBlob(done, "image/jpeg", quality));
    if (blob && blob.size <= 700 * 1024) break;
  }
  return new Promise((done, fail) => { const f = new FileReader(); f.onload = () => done(f.result.split(",")[1]); f.onerror = fail; f.readAsDataURL(blob); });
}
function redrawChart(id) {
  let within = null;
  if ($("panel").open && $("chartBox") && +$("chartBox").dataset.id === id) { $("chartBox").outerHTML = chartBox(tradeById(id)); fillChart(); within = $("panel"); }   // only this box, so a half-written note stays
  else if ($("tagDlg").open) { drawTagging(); within = $("tagDlg"); }
  else if ($("reviewDlg").open) { drawReview(); within = $("reviewDlg"); }
  const b = within && within.querySelector(`[data-chart-open="${id}"],[data-chart-pick="${id}"]`); if (b) b.focus({ preventScroll: true });
}
async function addChart(id, file, ask) {
  const t = tradeById(id); if (!t || !file || addChart.busy) return;
  if (ask && t.chart && !confirm("Replace the picture you saved for this trade?")) return;
  addChart.busy = true;
  try {
    let image; try { image = await shrinkChart(file); } catch (e) { alert("That picture couldn't be read. Try a PNG or JPEG screenshot."); return; }
    const r = await post("/api/picture/add", { key: t.note_key, image }); if (!r) return;
    render(r); redrawChart(id); toast("Chart saved.");
  } finally { addChart.busy = false; }
}
async function removeChart(id) {
  if (!confirm("Remove this picture from the trade? This can't be undone.")) return;
  const r = await post("/api/picture/remove", { key: tradeById(id).note_key }); if (!r) return;
  render(r); redrawChart(id); toast("Chart removed.");
}
async function openChart(id) {
  const t = tradeById(id); if (!t || !t.chart) return;
  if ($("replayDlg").open && rp.timer) { rpStop(); drawReplay(); }
  const src = await chartImage(t.chart); if (!src) return;
  $("chartDlg").innerHTML = `<div class="dlg-head"><div><h2 id="chTitle">Your chart</h2><p class="note">${esc(t.name)}, ${t.direction === "LONG" ? "bought" : "sold"} ${fmtDate(t.entry)}${t.time_known ? ", " + fmtTime(t.entry) : ""}</p></div>${closeBtn}</div>
    <button type="button" class="chart-full" aria-pressed="false" aria-label="Show at full size"><img alt="The chart picture you added to this trade"></button>`;
  $("chartDlg").querySelector("img").src = src;
  $("chartDlg").showModal();
}
$("chartDlg").addEventListener("click", e => { const b = e.target.closest(".chart-full"); if (!b) return;
  const r = b.querySelector("img").getBoundingClientRect(), x = e.detail ? (e.clientX - r.left) / r.width : 0, y = e.detail ? (e.clientY - r.top) / r.height : 0;
  const big = b.classList.toggle("big"); b.setAttribute("aria-pressed", big);
  if (big) { b.scrollLeft = x * b.scrollWidth - b.clientWidth / 2; b.scrollTop = y * b.scrollHeight - b.clientHeight / 2; }   // keep the spot you clicked in view
});
$("chartInput").onchange = async e => { const f = e.target.files[0]; e.target.value = ""; await addChart(chartFor, f); };
const chartTarget = () => {   // whose picture a paste or drop belongs to
  if ($("chartDlg").open) return null;
  if ($("panel").open) return $("chartBox") ? +$("chartBox").dataset.id : null;
  const c = $("tagDlg").open && tq && report.tagging[tq.mode][0]; return c ? c.ids[0] : null;
};
document.addEventListener("paste", e => {
  const id = chartTarget(), f = e.clipboardData && [...e.clipboardData.files].find(x => x.type.startsWith("image/"));
  if (id === null || !f || e.clipboardData.types.includes("text/plain")) return;   // copied text goes in the note as usual
  e.preventDefault(); addChart(id, f, true);
});
for (const id of ["panel", "tagDlg"]) ["dragover", "dragleave", "drop"].forEach(n => $(id).addEventListener(n, e => {
  if (!e.dataTransfer || !e.dataTransfer.types.includes("Files")) return;
  e.preventDefault(); const z = $(id).querySelector(".drop"); if (z) z.classList.toggle("over", n === "dragover");
  if (n === "drop" && chartTarget() !== null) addChart(chartTarget(), e.dataTransfer.files[0], true);
}));

/* ---------- Monthly report card ----------
   One month on one page. "Save as PDF" puts the same card in #printArea and opens the browser's own
   print window, so the file is made on this device and nothing is sent anywhere. */
let mcMonth = null;
const mcCard = () => report.months.find(m => m.month === mcMonth);
const mcVal = (v, k) => v === null || v === undefined ? "–" : k === "inr" ? inr(v) : k === "cost" ? inr(v, false) : k === "pct" ? v + "%" : String(v);
const mcDiff = (v, k) => v === null || v === undefined ? "–" : k === "inr" || k === "cost" ? (Math.round(v) ? inr(v) : "Same") : !v ? "Same" : `${v > 0 ? "+" : "−"}${Math.abs(v)}${k === "pct" ? " pts" : ""}`;
function mcBars(m) {
  const hi = Math.max(0, ...m.days.map(d => d.pnl)), lo = Math.min(0, ...m.days.map(d => d.pnl)), span = hi - lo || 1, room = 88;   // the bottom is kept for the rule dots
  const zero = room * hi / span, day = x => m.days.find(d => d.date === x);
  const bars = m.days.map(d => {
    const h = room * Math.abs(d.pnl) / span, label = `${fmtDate(d.date)}: ${inr(d.pnl)}${d.clean ? "" : ", broke a rule"}`;
    return `<button type="button" data-day="${d.date}" title="${label}" aria-label="${label}"><i class="${d.pnl < 0 ? "dn" : "up"}" style="height:${h}%;${d.pnl < 0 ? `top:${zero}%` : `bottom:${100 - zero}%`}"></i>${d.clean ? "" : "<em></em>"}</button>`;
  }).join("");
  return `<div class="mc-bars" role="group" aria-label="Result of each trading day"><span class="mc-zero" style="top:${zero}%"></span>${bars}</div>
    <div class="mc-ends note"><span>${fmt(m.days[0].date, { day: "numeric", month: "short" })}</span>${m.days.length > 1 ? `<span>${fmt(m.days[m.days.length - 1].date, { day: "numeric", month: "short" })}</span>` : ""}</div>
    <p class="note mt-1">${m.days.length > 1 ? `Best day ${fmtDate(m.best)}, ${inr(day(m.best).pnl)}. Worst day ${fmtDate(m.worst)}, ${inr(day(m.worst).pnl)}. ` : ""}${m.days.some(d => !d.clean) ? `<span class="mc-key"><i></i>Day you broke a rule</span>` : ""}</p>`;
}
function mcHtml(m) {
  const b = m.before, t = m.one_thing, est = m.closed_days - m.exact_days;
  return `<div class="mc"><div class="amount-l ${cls(m.pnl)}">${inr(m.pnl)}</div>
    <p class="note">${m.trades ? `${inr(m.gross)} before ${inr(m.charges, false)} in charges. ${plural(m.trades, "trade")} closed, won ${pct(m.win_rate)}. ${plural(m.green, "day")} up, ${m.red} down.` : "No trades closed this month, so there's no result yet."}</p>
    ${m.one_trade ? `<p class="note mt-1">Most of this result is one trade, ${inr(m.one_trade.net)}. Without it: <b>${inr(m.one_trade.without)}</b>.</p>` : ""}
    ${m.days.length ? mcBars(m) : ""}
    ${t ? `<div class="rv-one"><p class="kicker">${m.so_far ? "One thing for the rest of the month" : "One thing to carry forward"}</p><h3>${esc(t.title)}</h3><p>${esc(t.why)}</p></div>` : ""}
    ${b ? `<h3>Compared with ${esc(b.name)}</h3><table><thead><tr><th></th><th>${fmt(m.month + "-01", { month: "short" })}</th><th>${esc(b.name.slice(0, 3))}</th><th>Change</th></tr></thead><tbody>${b.rows.map(r => `<tr><th scope="row">${esc(r.label)}</th><td>${mcVal(r.now, r.kind)}</td><td>${mcVal(r.before, r.kind)}</td><td>${mcDiff(r.change, r.kind)}</td></tr>`).join("")}</tbody></table>${b.note ? `<p class="note mt-1">${esc(b.note)}</p>` : ""}` : `<p class="note mt-1">This is your first month here, so there's nothing to compare it with yet.</p>`}
    ${m.rules.length && m.trading_days ? `<h3>Your rules</h3><p class="note">You kept every rule on ${m.clean_days} of ${plural(m.trading_days, "trading day")}. Judged against the rules you have set now.${m.rules.filter(r => r.status === "broken").length > 1 ? " One trade can count under more than one rule." : ""}</p>
    ${m.rules.map(r => `<div class="rv-rule"><b>${esc(r.name)}</b><span class="badge ${RV_BADGE[r.status][0]}">${RV_BADGE[r.status][1]}</span><span class="note">${esc(r.text)}</span></div>`).join("")}` : ""}
    ${m.habits.length ? `<h3>Habits outside your rules</h3>${m.habits.map(h => `<div class="rv-rule"><b>${esc(h.title)}</b><b class="${cls(h.net)}">${inr(h.net)}</b><span class="note">${units(h)}${h.label ? `. ${esc(h.label)}${h.estimate ? ", an estimate" : ""}` : ""}</span></div>`).join("")}${m.habits.length > 1 ? `<p class="note mt-1">One trade can match several, so don't add these amounts together.</p>` : ""}` : ""}
    ${m.trades ? `<h3>Charges</h3><p class="note">${inr(m.charges, false)}: ${est ? (m.exact_days ? `exact on ${plural(m.exact_days, "day")}, estimated on ${est}` : "estimated") : "exact, from your ledger"}. ${chargeLine(m.charges_detail)}</p>` : ""}
    ${m.taken ? `<p class="note mt-1">${m.tagged} of ${plural(m.taken, "trade")} ${m.tagged === 1 && m.taken === 1 ? "has" : "have"} both a setup and a mood.</p>` : ""}</div>`;
}
function drawCard() {
  const i = report.months.findIndex(m => m.month === mcMonth), m = report.months[i];
  const arrow = (x, l, icon) => `<button type="button" class="btn ghost icon-only" data-mc="${x ? x.month : ""}" aria-label="${l}" ${x ? "" : "disabled"}><svg class="icon" aria-hidden="true"><use href="#${icon}"/></svg></button>`;
  $("cardDlg").innerHTML = `<div class="dlg-head"><h2 id="mcTitle" tabindex="-1">Monthly report card</h2>${closeBtn}</div>
    <div class="rv-day" style="margin-top:12px"><h3>${esc(m.name)}${m.so_far ? ` <span class="badge">So far</span>` : ""}</h3><div class="btns">${arrow(report.months[i - 1], "Previous month", "i-left")}${arrow(report.months[i + 1], "Next month", "i-right")}</div></div>
    ${report.source === "sample" ? `<p class="note">Made-up sample trades.</p>` : ""}${mcHtml(m)}
    <div class="rv-foot"><span class="note">Opens your print window. Choose Save as PDF, or the share icon on an iPhone.</span><button type="button" class="btn" id="mcPrint">Save as PDF</button></div>`;
}
function openCard(month) {
  if (!report || !report.months.length) return;
  document.querySelectorAll("dialog[open]").forEach(d => d.close());
  mcMonth = report.months.some(m => m.month === month) ? month : report.months[report.months.length - 1].month;
  drawCard(); $("cardDlg").showModal(); $("cardDlg").scrollTop = 0; $("mcTitle").focus({ preventScroll: true });
}
function printCard() {
  const m = mcCard(), title = document.title;
  $("printArea").innerHTML = `<div class="page"><h1>${esc(m.name)} report card${m.so_far ? " (so far)" : ""}</h1><p class="note">TradeMirror, made on ${new Date().toLocaleDateString("en-IN", { day: "numeric", month: "long", year: "numeric" })}.${report.source === "sample" ? " <b>Made-up sample trades.</b>" : ""} Describes past trades only. Not investment advice.</p>${mcHtml(m)}</div>`;
  document.body.classList.add("printing"); document.title = `TradeMirror report card ${m.name}`;   // the title becomes the file's name
  window.addEventListener("afterprint", () => { document.body.classList.remove("printing"); document.title = title; }, { once: true });
  window.print();
}
$("cardDlg").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b || b.disabled) return;
  if (b.dataset.mc) { mcMonth = b.dataset.mc; drawCard(); $("cardDlg").scrollTop = 0; $("mcTitle").focus({ preventScroll: true }); }
  else if (b.id === "mcPrint") printCard();
});

/* ---------- Your files ---------- */
function renderFiles(r) {
  const files = r.files || { tradebook: [], ledger: [] }, y = { day: "numeric", month: "short", year: "numeric" };
  const row = (f, count) => `<div class="file"><span><b>${esc(f.name)}</b><br><span class="note">${f.first === f.last ? fmt(f.first, y) : `${fmt(f.first, { day: "numeric", month: "short" })} to ${fmt(f.last, y)}`} · ${count(f.count)} · added ${fmtDate(f.added)}</span></span><button class="btn ghost" data-remove-file="${esc(f.id)}" data-name="${esc(f.name)}">Remove</button></div>`;
  $("tbList").innerHTML = files.tradebook.length ? files.tradebook.map(f => row(f, n => n === 1 ? "1 buy or sell" : `${n} buys and sells`)).join("") : `<p class="note empty">None yet. Until you add one, the app shows made-up sample trades.</p>`;
  $("ledList").innerHTML = files.ledger.map(f => row(f, n => plural(n, "trading day"))).join("");
  $("ledgerText").textContent = files.ledger.length ? "For each day, the most recently added ledger is used." : "Optional. Add your broker's financial ledger the same way: it gives the exact charges for each day; otherwise they're estimated.";
}
async function removeFile(id, name) {
  if (!confirm(`Remove “${name}” from your journal?\n\nIts trades leave your history unless another file has them. Your notes are kept. The original file on your device isn't touched.`)) return;
  const r = await post("/api/files/remove", { id });
  if (r) { filter = blank(); render(r); $("impReview").hidden = $("impBad").hidden = true; $("impMsg").hidden = false; $("impMsg").textContent = `Removed “${name}”.`; }
}

/* ---------- Actions ---------- */
$("rulesForm").onsubmit = async e => {
  e.preventDefault();
  const r = await post("/api/settings", { max_trades_per_day: $("maxTrades").value, daily_loss_limit: $("lossLimit").value, revenge_window_minutes: $("window").value, no_expiry: $("noExpiry").checked });
  if (r) { render(r); toast("Rules saved. Score and audit recalculated."); }
};
$("setupAddForm").onsubmit = async e => {
  e.preventDefault(); const v = $("setupNew").value.trim(); if (!v) return;
  const r = await post("/api/settings", { setups: [...report.settings.setups, v] }); if (r) { $("setupNew").value = ""; render(r); toast(`Added ${v}.`); }
};
$("stopForm").onsubmit = async e => {
  e.preventDefault();
  const r = await post("/api/settings", { default_stop_pct: $("defStop").value === "" ? null : $("defStop").value, include_late_stops: $("lateStops").checked });
  if (r) { render(r); toast(r.settings.default_stop_pct ? `Default stop ${r.settings.default_stop_pct}% saved. It applies to trades entered from now on.` : "Saved. No default stop."); }
};
$("lateStops").onchange = async e => { const r = await post("/api/settings", { include_late_stops: e.target.checked }); if (r) { render(r); toast(e.target.checked ? "Stops added later now count in the risk numbers." : "Stops added later are left out again."); } };
$("bulkApply").onclick = async () => {
  const setup = $("bulkSetup").value || null, n = picked.size;
  const r = await post("/api/tags/setup", { keys: [...picked], setup }); if (r) { picked.clear(); render(r); toast(setup ? `${plural(n, "trade")} tagged ${setup}.` : `Setup cleared on ${plural(n, "trade")}.`); }
};
$("bulkClear").onclick = () => { picked.clear(); renderTrades(); };
$("simForm").addEventListener("input", runSim); $("simForm").addEventListener("change", runSim);
$("simForm").onsubmit = e => e.preventDefault();
$("simMine").onclick = () => { const s = report.settings; setSimRules({ trade_limit: s.max_trades_per_day || undefined, daily_stop: s.daily_loss_limit || undefined, cool_off: s.revenge_window_minutes || undefined, no_expiry: s.no_expiry }); };
$("simClear").onclick = () => setSimRules({});
$("commitForm").onsubmit = async e => {
  e.preventDefault();
  const params = {}; document.querySelectorAll("#cParams [data-cp]").forEach(i => params[i.dataset.cp] = i.value);
  const r = await post("/api/commitment/create", { kind: $("cKind").value, params, week: commitWeek });
  if (r) { render(r); toast("Commitment saved. It counts trades entered from now on."); }
};
$("cCancel").onclick = () => renderCommitment(report);
$("ratesForm").onsubmit = async e => {
  e.preventDefault();
  const rates = {}; document.querySelectorAll("[data-rate]").forEach(i => rates[i.dataset.rate] = i.value);
  const r = await post("/api/settings", { charge_rates: rates });
  if (r) { render(r); toast("Charges saved. Days without a ledger are recalculated."); }
};
document.querySelectorAll("#chartSeg button").forEach(b => b.onclick = () => { chartView = b.dataset.view; document.querySelectorAll("#chartSeg button").forEach(x => { x.classList.toggle("on", x === b); x.setAttribute("aria-pressed", x === b); }); renderChart(true); });
$("calPrev").onclick = () => shiftMonth(-1); $("calNext").onclick = () => shiftMonth(1);

const sendFile = (path, f) => f.arrayBuffer().then(b => api(path, b, f.name));
// Tradebooks and ledgers can be added together: each file is recognised first, then ledgers go in before
// trades, so the charges are already exact when the trades arrive. A file that can't be used doesn't stop the others.
async function addFiles(list, say) {
  const files = [...list], many = files.length > 1, good = [], lines = [], bad = [];
  if (!files.length) return null;
  let last = null, date = null;
  say(files.length === 1 ? `Reading ${files[0].name}…` : `Reading ${files.length} files…`);
  for (const f of files) {
    const k = await sendFile("/api/file-kind", f); if (!k) return null;
    if (k.kind) good.push({ f, kind: k.kind }); else bad.push(`${f.name}: ${k.error}`);
  }
  good.sort((a, b) => (a.kind === "ledger" ? 0 : 1) - (b.kind === "ledger" ? 0 : 1));
  for (const { f, kind } of good) {
    say(`Adding ${f.name}…`);
    const r = await sendFile(kind === "ledger" ? "/api/upload-ledger" : "/api/upload", f);
    if (!r) { bad.push(`${f.name}: ${$("error").textContent}`); $("error").hidden = true; continue; }
    last = r; const u = r.upload_result;
    lines.push((many ? `${f.name}: ` : "") + u.message);
    for (const d of u.new_dates || []) if ((!date || d > date) && r.reviews.some(x => x.date === d)) date = d;
  }
  if (last) { if (navigator.storage && navigator.storage.persist) navigator.storage.persist().catch(() => {}); filter = blank(); render(last); toast(lines[lines.length - 1]); }
  say(lines.join("\n"), bad.join("\n"));
  return { date };
}
// Messages go to the window the files were added from: what was added in one box, what couldn't be in another.
const sayImport = (text, bad = "") => { if (!$("importDlg").open) $("importDlg").showModal(); for (const [id, x] of [["impMsg", text], ["impBad", bad]]) { $(id).hidden = !x; $(id).textContent = x; } };
const sayReview = (text, bad = "") => { if (!$("reviewDlg").open) $("reviewDlg").showModal(); rv.msg = text; rv.bad = bad; drawReview(); };
async function takeFiles(list) {
  if (addFiles.busy) return; addFiles.busy = true;
  try {
    if ($("reviewDlg").open) { const out = await addFiles(list, sayReview); if (out && out.date) { rv.date = out.date; drawReview(); } else if (out && !rv.date && report.reviews.length) { rv.date = report.reviews[report.reviews.length - 1].date; drawReview(); } }
    else { $("impReview").hidden = true; const out = await addFiles(list, sayImport); if (out && out.date) { $("impReview").hidden = false; $("impReview").dataset.review = out.date; $("impReview").textContent = `Review ${fmtDate(out.date)}`; } }
  } finally { addFiles.busy = false; }
}
/* ---------- Backup, restore, erase ---------- */
$("backupBtn").onclick = async () => {
  const b = await post("/api/backup"); if (!b) return;
  const a = document.createElement("a"), url = URL.createObjectURL(new Blob([JSON.stringify(b)], { type: "application/json" }));
  a.href = url; a.download = `trademirror-backup-${iso(new Date())}.json`; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  toast("Backup downloaded. Keep it somewhere private.");
};
$("restoreBtn").onclick = () => $("restoreInput").click();
$("restoreInput").onchange = async e => {
  const f = e.target.files[0]; e.target.value = ""; if (!f) return;
  if (!confirm(`Restore “${f.name}”?\n\nEverything saved in this browser now is replaced by the backup.`)) return;
  const r = await api("/api/restore", await f.arrayBuffer()); if (r) { filter = blank(); render(r); toast("Backup restored."); }
};
$("eraseBtn").onclick = async () => {
  if (!confirm("Erase everything?\n\nYour trades, ledgers, notes, chart pictures and settings are deleted from this browser. This can't be undone unless you have a backup.")) return;
  const r = await post("/api/erase"); if (r) { filter = blank(); render(r); toast("Everything was erased."); }
};
$("importBtn").onclick = () => { $("impMsg").hidden = $("impBad").hidden = $("impReview").hidden = true; $("importDlg").showModal(); };
$("fileInput").onchange = async e => { const fs = [...e.target.files]; e.target.value = ""; await takeFiles(fs); };
for (const id of ["importDlg", "reviewDlg"]) ["dragover", "dragleave", "drop"].forEach(n => $(id).addEventListener(n, e => {
  e.preventDefault(); const z = $(id).querySelector(".drop"); if (z) z.classList.toggle("over", n === "dragover");
  if (n === "drop") takeFiles([...e.dataTransfer.files]);
}));

const setFilter = (k, v) => { filter[k] = v; renderTrades(); };
$("fText").oninput = e => setFilter("text", e.target.value); $("fResult").onchange = e => setFilter("result", e.target.value);
$("fFlag").onchange = e => setFilter("flag", e.target.value); $("fMonth").onchange = e => setFilter("month", e.target.value);
$("fMood").onchange = e => setFilter("mood", e.target.value);
$("fSetup").onchange = e => setFilter("setup", e.target.value);
$("clearFilter").onclick = () => { filter = blank(); renderTradeFilters(); renderTrades(); };
const showTrades = f => { filter = { ...blank(), ...f }; renderTradeFilters(); renderTrades(); go("allTrades"); };

// One click handler for everything that is redrawn: days, weeks, trades, habit and audit buttons.
document.addEventListener("click", async e => {
  if (e.target.matches(".pick")) {   // selecting trades for bulk tagging never opens the trade
    e.stopPropagation();
    if (e.target.id === "pickAll") document.querySelectorAll("#tradeTable [data-pick]").forEach(c => { c.checked = e.target.checked; e.target.checked ? picked.add(c.dataset.pick) : picked.delete(c.dataset.pick); });
    else e.target.checked ? picked.add(e.target.dataset.pick) : picked.delete(e.target.dataset.pick);
    $("bulkBar").hidden = !picked.size; $("bulkCount").textContent = `${plural(picked.size, "trade")} selected`;
    return;
  }
  if (e.target.closest('[data-step="add"]')) { $("importBtn").click(); return; }
  if (e.target.closest("[data-pick-files]")) { $("fileInput").click(); return; }
  const st = e.target.closest("[data-st]");
  if (st) { saveStrategy(st); return; }
  const like = e.target.closest("[data-like]");
  if (like) { seeLike(like); return; }
  const cOpen = e.target.closest("[data-chart-open],[data-chart-pick],[data-chart-remove]");
  if (cOpen) {
    const d = cOpen.dataset;
    if (d.chartOpen) openChart(+d.chartOpen); else if (d.chartRemove) removeChart(+d.chartRemove);
    else { chartFor = +d.chartPick; $("chartInput").click(); }
    return;
  }
  const pOpen = e.target.closest("[data-replay]");
  if (pOpen) { openReplay(pOpen.dataset.replay); return; }
  const mOpen = e.target.closest("[data-report-card]");
  if (mOpen) { openCard(mOpen.dataset.reportCard); return; }
  const rOpen = e.target.closest("[data-review]");
  if (rOpen) { const v = rOpen.dataset.review; openReview(v, v === "files" ? 1 : 0); return; }
  const tOpen = e.target.closest("[data-tag-open]");
  if (tOpen) { openTagging(tOpen.dataset.tagOpen); return; }
  const sAct = e.target.closest("[data-sim-load],[data-sim-del]");
  if (sAct) {
    const sc = (report.scenarios || []).find(x => x.id === (sAct.dataset.simLoad || sAct.dataset.simDel));
    if (sAct.dataset.simLoad && sc) { setSimRules(sc.rules); toast(`Loaded “${sc.name}”.`); }
    else if (sc && confirm(`Delete the scenario “${sc.name}”?`)) { const r = await post("/api/scenario/delete", { id: sc.id }); if (r) { render(r); toast("Scenario deleted."); } }
    return;
  }
  const wk = e.target.closest("[data-week-pick]");
  if (wk && !wk.disabled) { commitWeek = wk.dataset.weekPick; document.querySelectorAll("[data-week-pick]").forEach(b => { b.classList.toggle("on", b === wk); b.setAttribute("aria-pressed", b === wk); }); return; }
  const cAct = e.target.closest("[data-commit-drop],[data-commit-repeat],[data-commit-change],[data-commit-from]");
  if (cAct) {
    const d = cAct.dataset;
    if (d.commitDrop) { if (!confirm("Drop this commitment? It stays in your history, marked as dropped.")) return; const r = await post("/api/commitment/drop", { id: d.commitDrop }); if (r) { render(r); toast("Commitment dropped."); } }
    else if (d.commitRepeat) { const r = await post("/api/commitment/repeat", { id: d.commitRepeat }); if (r) { render(r); toast("Repeated for the next trading week."); } }
    else if (d.commitChange) { const old = report.commitments.review; showCommitForm(old.kind, old.params, "", true); }
    else if (d.commitFrom) {
      const m = commitPrefill[+d.commitFrom];
      if (report.commitments.active) { toast("You already have a commitment. Drop it on the Overview first."); go("commitSec"); return; }
      go("commitSec"); showCommitForm(m.kind, m.params, m.note, true);
    }
    return;
  }
  const del = e.target.closest("[data-del-setup]");
  if (del) {
    const name = del.dataset.delSetup, inUse = report.trades.filter(t => t.setup === name).length;
    if (inUse && !confirm(`Remove “${name}” from your list?\n\n${plural(inUse, "trade")} tagged ${name} keep their tag; you just can't pick it for new trades.`)) return;
    const r = await post("/api/settings", { setups: report.settings.setups.filter(x => x !== name) }); if (r) { render(r); toast(`Removed ${name} from your list.`); }
    return;
  }
  const el = e.target.closest("[data-close],[data-trade],[data-day],[data-week],[data-sort],[data-pattern],[data-auditlist],[data-action],[data-go],[data-theme-set],[data-mood],[data-group],[data-go-trades],[data-remove-file]");
  if (e.target.matches("dialog")) { const b = e.target.getBoundingClientRect(); if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom) e.target.close(); }
  if (!el) return;
  const d = el.dataset;
  if ("close" in d) el.closest("dialog").close();
  else if (d.mood) {
    const on = el.getAttribute("aria-pressed") !== "true";
    el.parentNode.querySelectorAll("[data-mood]").forEach(b => b.setAttribute("aria-pressed", b === el && on));
    noteDirty = true; $("noteState").textContent = "Not saved yet";
  }
  else if (d.group) { const g = groupLists[d.group]; showTrades({ ids: new Set(g.ids), idsTitle: g.title }); }
  else if (d.goTrades) showTrades({ mood: d.goTrades });
  else if (d.removeFile) removeFile(d.removeFile, d.name);
  else if (d.trade) openTrade(+d.trade);
  else if (d.day) openDay(d.day);
  else if (d.week) { week = d.week; renderCalendar(); document.querySelector(`[data-week="${week}"]`).focus(); }
  else if (d.sort) { sort = { key: d.sort, dir: sort.key === d.sort ? -sort.dir : d.sort === "name" ? 1 : -1 }; renderTrades(); document.querySelector(`[data-sort="${d.sort}"]`).focus(); }
  else if (d.pattern) showTrades({ flag: d.pattern });
  else if (d.auditlist) { const a = report.audit[d.auditlist]; showTrades({ ids: new Set(a.trade_ids), idsTitle: a.name }); }
  else if (d.go) go(d.go);
  else if ("themeSet" in d) setTheme(d.themeSet);
  else if (d.action) {
    const a = report.audit[d.action].action; el.disabled = true;
    const r = await post("/api/settings", a.settings); el.disabled = false;
    if (r) { render(r); toast(a.settings.no_expiry ? "Rule turned on: no expiry-day trades. Score and audit recalculated." : `Trade limit is now ${a.settings.max_trades_per_day} a day. Score and audit recalculated.`); }
  }
});

function setTheme(t) {
  t = ["auto", "light", "dark"].includes(t) ? t : "dark";
  if (t === "auto") delete document.documentElement.dataset.theme; else document.documentElement.dataset.theme = t;
  try { localStorage.setItem("tj-theme", t); } catch (e) {}
  document.querySelectorAll("#themeSeg button").forEach(b => { const o = b.dataset.themeSet === t; b.classList.toggle("on", o); b.setAttribute("aria-pressed", o); });
  if (report) renderChart(false);
}
let savedTheme = "dark"; try { savedTheme = localStorage.getItem("tj-theme") || "dark"; } catch (e) {}
setTheme(savedTheme);

/* ---------- Screens ----------
   The address ends in a screen (#overview, #patterns, #trades, #settings) or a section inside one
   (#audit, #rulesSec, #byDay...), which opens its screen and scrolls there. Back and forward work. */
const SCREENS = { overview: "Overview", patterns: "Patterns", trades: "Trades", settings: "Settings" };
function route() {
  const target = location.hash.slice(1) || "overview", el = $(target), home = el && el.closest(".screen"), screen = home ? home.id : "overview";
  Object.keys(SCREENS).forEach(id => $(id).hidden = id !== screen);
  document.querySelectorAll(".nav a").forEach(a => a.dataset.tab === screen ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $("pageTitle").textContent = SCREENS[screen]; document.title = `${SCREENS[screen]} · TradeMirror`;
  $("commitSec").hidden = target !== "commitSec";     // opened from the Overview's action card
  const fold = home && el.closest("details"); if (fold) fold.open = true;
  const tabs = $(screen).querySelectorAll(".sub-view");
  if (tabs.length) {                                  // a link to a section opens the tab it's on
    const view = (el.closest(".sub-view") || tabs[0]).id;
    tabs.forEach(v => v.hidden = v.id !== view);
    $(screen).querySelectorAll(".tabs button").forEach(b => { const o = b.dataset.go === view; b.classList.toggle("on", o); b.setAttribute("aria-pressed", o); });
  }
  $("tip").style.display = "none"; if ($("panel").open) $("panel").close();
  if (report && screen !== route.last) {   // opening a screen replays its numbers and chart
    animateNumbers($(screen), true);
    if (screen === "overview") { renderChart(true); setRing(report.discipline.score, true); }
  }
  route.last = screen;
  const jump = () => !home || SCREENS[target] || el.classList.contains("sub-view") ? window.scrollTo(0, 0) : el.scrollIntoView({ block: "start" });
  jump(); setTimeout(jump, 0); // again after the browser's own jump
}
$("more").addEventListener("toggle", () => { if ($("more").open && report) { animateNumbers($("more"), true); setRing(report.discipline.score, true); } });
function go(target) { if (location.hash === "#" + target) route(); else location.hash = target; }
window.addEventListener("hashchange", route);
new ResizeObserver(() => { if (report) renderChart(false); }).observe($("chart"));

route();
load().then(r => { if (r) route(); else $("range").textContent = ""; });
