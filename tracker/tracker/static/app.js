const $ = (id) => document.getElementById(id);
const TWO_HOURS = 7200;
const VIEWS = ["now", "week", "trains", "record"];
let lang = localStorage.lang || navigator.languages.map((l) => l.slice(0, 2)).find((l) => l in TEXT) || "en";
let state = null;
let loadedAt = 0;
let insights = null;
let hour = null; // the hour picked in the week view

const t = (key, values = {}) => TEXT[lang][key].replace(/\{(\w+)\}/g, (_, k) => values[k]);
const clock = (ts, options = { hour: "numeric", minute: "2-digit" }) =>
  new Intl.DateTimeFormat(`${lang}-IN`, { ...options, timeZone: "Asia/Kolkata" }).format(ts * 1000);
// Hour of the day in IST. 00:00 IST is 18:30 UTC the day before.
const hourName = (h) => clock(h * 3600 - 19800, { hour: "numeric" });
const today = () => (new Date(Date.now() + 19800000).getUTCDay() + 6) % 7;
const nowTs = () => state.now + Math.round((performance.now() - loadedAt) / 1000);
const median = (list) => list.sort((a, b) => a - b)[Math.floor(list.length / 2)];
const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};
const tile = (label, value, note = "") => {
  const div = el("div");
  div.append(el("dt", label), el("dd", value), el("dd", note));
  return div;
};
const duration = (min) => min < 60 ? t("min", { m: min }) : t("hm", { h: Math.floor(min / 60), m: min % 60 });
const lateness = (m) => m === null ? t("no_past") : m > 0 ? t("usually", { m }) : t("usually_ok");

// The address holds the open view and its choice, such as #week/5 or #trains/DEMU.
function route() {
  const [name, arg] = decodeURIComponent(location.hash.slice(1)).split("/");
  return { view: VIEWS.includes(name) ? name : "now", arg };
}

function drawText() {
  document.documentElement.lang = lang;
  document.title = t("title");
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = t(e.dataset.t);
  const checked = [...document.querySelectorAll("#days input")].map((i) => i.checked);
  $("days").replaceChildren(...TEXT[lang].weekdays.map((name, i) => {
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.name = "day";
    box.value = i;
    box.checked = checked.length ? checked[i] : i < 5;
    label.append(box, name);
    return label;
  }));
  $("plan").replaceChildren(...[0, 5, 10, 15, 20, 30, 45].map((m) => {
    const label = el("label");
    const box = el("input");
    box.type = "radio";
    box.name = "plan";
    box.value = m;
    box.checked = m === Number(localStorage.plan ?? 10);
    label.append(box, el("span", m ? t("in_min", { m }) : t("plan_now")));
    return label;
  }));
  const sort = $("sort").value || "time";
  $("sort").replaceChildren(new Option(t("by_time"), "time"), new Option(t("by_late"), "late"));
  $("sort").value = sort;
}

function drawStatus() {
  const { status: s, feed, closures } = state;
  const now = nowTs();
  const current = closures.find((c) => c.shut <= now && now < c.open);
  const next = closures.find((c) => c.shut > now);
  const shut = s.state === "shut" || s.state === "likely_shut";
  $("status").dataset.state = s.state;
  $("headline").textContent = t(s.state);
  $("basis").textContent = {
    shut: reported, open: reported,
    likely_shut: () => current ? t(current.live ? "by_live" : "by_timetable") : "",
    no_train_due: () => t("goods"),
    not_sure: () => t("no_feed"),
  }[s.state]();
  const inMin = (ts) => Math.max(1, Math.round((ts - now) / 60));
  $("next").textContent = shut && current ? t("opens_in", { m: inMin(current.open), t: clock(current.open) })
    : !shut && next && feed.ok
      ? t(next.shut - now < 3600 ? "closes_in" : "next_later", { m: inMin(next.shut), t: clock(next.shut) }) : "";
  $("updated").textContent = feed.updated ? t("updated", { t: clock(feed.updated) }) : "";

  function reported() {
    const who = s.people > 1 ? t("people", { n: s.people }) : t("person");
    return t("by_people", { n: who, m: Math.round((now - s.reported_at) / 60) });
  }
}

function drawPlan() {
  const { closures, feed } = state;
  const at = nowTs() + document.querySelector("#plan input:checked").value * 60;
  const hit = closures.find((c) => c.shut <= at && at < c.open);
  const near = closures.find((c) => c.shut - c.spread <= at && at < c.open + c.spread);
  const next = closures.find((c) => c.shut > at);
  const [kind, note] = !feed.ok ? ["unknown", t("no_feed")]
    : hit ? ["shut", t("v_wait", { t: clock(hit.open) })]
    : near ? ["maybe", t("v_close", { a: clock(near.shut), b: clock(near.open) })]
    : ["clear", next ? t("v_next", { t: clock(next.shut) }) : t("v_none")];
  $("verdict").dataset.v = kind;
  $("verdict").firstElementChild.textContent = t(`v_${kind}`, { t: clock(at) });
  $("verdict").lastElementChild.textContent = note;
}

function drawClosures() {
  const { closures, feed } = state;
  const now = nowTs();
  const end = now + TWO_HOURS;
  const soon = closures.filter((c) => c.open > now && c.shut < end);
  const bar = (from, to, cls) => {
    const i = el("i", undefined, cls);
    const a = Math.max(from, now);
    i.style.left = `${(a - now) / TWO_HOURS * 100}%`;
    i.style.width = `${Math.max(0, Math.min(to, end) - a) / TWO_HOURS * 100}%`;
    return i;
  };
  $("strip").replaceChildren(...soon.map((c) => bar(c.shut - c.spread, c.open + c.spread, "maybe")),
    ...soon.map((c) => bar(c.shut, c.open)));
  $("ticks").replaceChildren(...[0, 1, 2, 3, 4].map((i) => el("span", clock(now + i * 1800))));
  $("closures").replaceChildren(...soon.map((c) => {
    const li = el("li");
    li.append(el("b", t("range", { a: clock(c.shut - c.spread), b: clock(c.shut + c.spread), c: clock(c.open) })),
      el("br"), el("small", `${c.trains.join(", ")} (${t(c.live ? "live" : "timetable")})`));
    return li;
  }));
  // A gap counts only if it survives the forecast being early or late.
  const gaps = [];
  let from = now;
  for (const c of soon) {
    if (c.shut - c.spread - from >= 300) gaps.push(`${clock(from)} - ${clock(c.shut - c.spread)}`);
    from = Math.max(from, c.open + c.spread);
  }
  if (end - from >= 300) gaps.push(`${clock(from)} - ${clock(end)}`);
  $("gaps").textContent = !soon.length ? t(feed.ok ? "none" : "unknown_closures")
    : gaps.length ? t("gaps", { g: gaps.join(", ") }) : "";
}

function drawComing() {
  $("coming").replaceChildren(...state.trains.filter((x) => x.dep > nowTs()).slice(0, 8).map((x) => {
    const li = el("li");
    const running = x.delay === null ? t("no_live")
      : x.delay > 0 ? t("late_now", { m: x.delay }) : x.delay < 0 ? t("early_now", { m: -x.delay }) : t("on_time");
    li.append(el("b", `${x.number} ${x.name}`), el("span", clock(x.dep)), el("small", lateness(x.usual)), el("small", running));
    return li;
  }));
}

function drawNow() {
  if (!state) return;
  drawStatus();
  drawPlan();
  drawClosures();
  drawComing();
}

async function load() {
  try {
    const r = await fetch("api/state");
    if (!r.ok) throw new Error(r.status);
    state = await r.json();
    loadedAt = performance.now();
    $("alert-section").hidden = !state.push_key;
    drawNow();
  } catch {
    // An old answer must not stay on screen looking current.
    state = null;
    $("status").dataset.state = "not_sure";
    $("headline").textContent = t("not_sure");
    $("basis").textContent = t("offline");
    $("next").textContent = $("updated").textContent = "";
    for (const id of ["strip", "ticks", "closures", "coming"]) $(id).replaceChildren();
    delete $("verdict").dataset.v;
    $("verdict").firstElementChild.textContent = t("v_unknown");
    $("verdict").lastElementChild.textContent = t("offline");
    $("gaps").textContent = t("unknown_closures");
  }
}

const total = (d) => d.minutes.reduce((a, b) => a + b, 0);

function drawWeek() {
  const { week, unscheduled } = insights;
  const picked = Number(route().arg ?? today());
  const names = TEXT[lang].weekdays;
  const dayName = (i) => clock((i + 4) * 86400, { weekday: "long" }); // 5 January 1970 was a Monday
  const most = Math.max(...week.flatMap((d) => d.minutes), 1);
  const hours = el("div", undefined, "hours");
  hours.append(el("span"), ...week[0].minutes.map((_, h) => el("span", h % 6 ? "" : hourName(h))));
  $("heat").replaceChildren(hours, ...week.map((d, i) => {
    const row = el("button");
    row.type = "button";
    row.setAttribute("aria-pressed", i === picked);
    row.setAttribute("aria-label", `${dayName(i)}: ${duration(total(d))}`);
    row.append(el("span", names[i]), ...d.minutes.map((m, h) => {
      const cell = el("i");
      cell.append(el("b"));
      cell.firstChild.style.opacity = m / most;
      cell.title = t("hour_read", { a: hourName(h), b: hourName((h + 1) % 24), m });
      return cell;
    }));
    row.onclick = () => { hour = null; history.replaceState(null, "", `#week/${i}`); drawWeek(); $("heat").children[i + 1].focus(); };
    return row;
  }));

  const d = week[picked];
  const busiest = d.minutes.indexOf(Math.max(...d.minutes));
  const longest = [...d.gaps].sort((a, b) => (b.to - b.from) - (a.to - a.from))[0];
  $("day-title").textContent = dayName(picked);
  $("day-tiles").replaceChildren(
    tile(t("day_closures"), d.closures),
    tile(t("day_shut"), duration(total(d)), t("of_day", { p: Math.round(total(d) / 14.4) })),
    tile(t("day_busiest"), hourName(busiest), t("hour_read", { a: hourName(busiest), b: hourName((busiest + 1) % 24), m: d.minutes[busiest] })),
    ...longest ? [tile(t("day_calm"), duration(Math.round((longest.to - longest.from) / 60)), `${clock(longest.from)} - ${clock(longest.to)}`)] : []);

  hour ??= busiest;
  const read = (h) => t("hour_read", { a: hourName(h), b: hourName((h + 1) % 24), m: d.minutes[h] })
    + (unscheduled[h] ? `. ${t("extra", { d: unscheduled[h] })}` : "");
  $("hour-readout").textContent = read(hour);
  $("hours").replaceChildren(...d.minutes.map((m, h) => {
    const b = el("button");
    b.type = "button";
    b.setAttribute("aria-label", read(h));
    b.setAttribute("aria-pressed", h === hour);
    const fill = el("i");
    fill.style.height = `${m / Math.max(...d.minutes, 1) * 100}%`;
    b.append(fill);
    b.onclick = b.onpointerenter = b.onfocus = () => {
      hour = h;
      $("hour-readout").textContent = read(h);
      for (const x of $("hours").children) x.setAttribute("aria-pressed", x === b);
    };
    return b;
  }));
  $("hour-axis").replaceChildren(...[0, 6, 12, 18, 0].map((h) => el("span", hourName(h))));
  $("day-gaps").replaceChildren(...d.gaps.map((g) => {
    const li = el("li");
    li.append(el("b", `${clock(g.from)} - ${clock(g.to)}`), el("span", duration(Math.round((g.to - g.from) / 60))));
    return li;
  }));
}

function drawTrains() {
  const all = insights.trains;
  const type = route().arg || "";
  $("type").replaceChildren(new Option(t("all"), ""), ...[...new Set(all.map((x) => x.type))].sort().map((x) => new Option(x, x)));
  $("type").value = type;
  const words = $("q").value.toLowerCase().trim();
  const shown = all.filter((x) => (!type || x.type === type)
    && [x.number, x.name, x.source, x.destination].join(" ").toLowerCase().includes(words));
  if ($("sort").value === "late") shown.sort((a, b) => (b.usual ?? -999) - (a.usual ?? -999));
  $("train-count").textContent = shown.length ? t("count", { n: shown.length }) : t("no_match");
  $("trains").replaceChildren(...shown.map((x) => {
    const li = el("li");
    const [h, m] = x.dep.split(":");
    const days = x.days.length === 7 ? t("daily") : [...x.days].map((d) => TEXT[lang].weekdays[d]).join(", ");
    const facts = [t("to_place", { a: x.source, b: x.destination }), days];
    if (!x.halt) facts.push(t("passes"));
    if (x.on_time !== null) facts.push(t("on_time_share", { p: Math.round(x.on_time) }));
    li.append(el("b", `${x.number} ${x.name}`), el("span", clock(h * 3600 + m * 60 - 19800)),
      el("small", facts.join(" · ")), el("small", lateness(x.usual)));
    return li;
  }));
}

function bars(id, rows) {
  const most = Math.max(...rows.map((r) => r[1]), 1);
  $(id).replaceChildren(...rows.map(([label, value]) => {
    const li = el("li");
    const track = el("div");
    const fill = el("i");
    fill.style.width = `${Math.max(0, value) / most * 100}%`;
    track.append(fill);
    li.append(el("span", label), track, el("span", t("min", { m: value })));
    return li;
  }));
}

function drawRecord() {
  const known = insights.trains.filter((x) => x.usual !== null);
  const groups = (key) => {
    const out = {};
    for (const x of known) (out[key(x)] ??= []).push(x.usual);
    return Object.entries(out).map(([k, list]) => [k, median(list)]);
  };
  const { live, timetable } = insights.errors;
  const miss = (label, e) => tile(label, e.n ? t("min", { m: e.typical }) : "-", e.n ? t("miss_note", { c: e.within_10, n: e.n }) : t("no_data"));
  $("record-tiles").replaceChildren(
    miss(t("miss_live"), live), miss(t("miss_table"), timetable),
    tile(t("average_late"), known.length ? t("min", { m: median(known.map((x) => x.usual)) }) : "-"),
    tile(t("with_past"), `${known.length} / ${insights.trains.length}`));
  bars("late-type", groups((x) => x.type).sort((a, b) => b[1] - a[1]));
  bars("late-time", groups((x) => Math.floor(parseInt(x.dep) / 3)).map(([k, v]) => [`${hourName(k * 3)} - ${hourName((k * 3 + 3) % 24)}`, v]));
  const ranked = [...known].sort((a, b) => b.usual - a.usual).map((x) => [`${x.number} ${x.name}`, x.usual]);
  bars("most-late", ranked.slice(0, 5));
  bars("least-late", ranked.slice(-5).reverse());
  $("past").replaceChildren(...insights.past_days.map((d) => {
    const row = el("tr");
    row.append(el("td", clock(d.start, { weekday: "short", day: "numeric", month: "short" })), el("td", d.seen),
      el("td", d.late === null ? "-" : t("min", { m: d.late })), el("td", d.very_late), el("td", d.cancelled));
    return row;
  }));
  const a = insights.accuracy;
  $("accuracy").textContent = a.taps ? t("accuracy", { c: a.close, n: a.taps }) : t("accuracy_none");
}

async function show() {
  const { view } = route();
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== view;
  for (const a of document.querySelectorAll("#nav a")) {
    if (a.hash === `#${view}`) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  if (view === "now") return drawNow();
  if (!insights) {
    $("load-note").textContent = t("loading");
    const r = await fetch("api/insights").catch(() => null);
    const data = r?.ok ? await r.json() : null;
    if (!data?.trains.length) {
      $(`view-${view}`).hidden = true;
      return $("load-note").textContent = t("load_failed");
    }
    insights = data;
    $("load-note").textContent = "";
    return show();
  }
  ({ week: drawWeek, trains: drawTrains, record: drawRecord })[view]();
}

for (const b of document.querySelectorAll("[data-kind]")) {
  b.onclick = async () => {
    b.disabled = true;
    const r = await post("api/report", { kind: b.dataset.kind });
    $("thanks").textContent = t(r?.ok ? "thanks" : r?.status === 429 ? "too_soon" : "failed");
    b.disabled = false;
    load();
  };
}

const post = (url, body) => fetch(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
}).catch(() => null);
const minutes = (id) => { const [h, m] = $(id).value.split(":"); return h * 60 + +m; };
const chosen = () => ({
  days: [...document.querySelectorAll("#days input:checked")].map((i) => i.value).join(""),
  from_min: minutes("from"), to_min: minutes("to"),
});

async function subscribe(extra, done) {
  $("alert-note").textContent = "";
  if (await Notification.requestPermission() !== "granted") return $("alert-note").textContent = t("blocked");
  let r = null;
  try {
    const reg = await navigator.serviceWorker.ready;
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: state.push_key });
    r = await post("api/subscribe", { ...sub.toJSON(), lang, ...extra });
  } catch (e) {
    console.error(e);
  }
  $("alert-note").textContent = t(r?.ok ? done : "failed");
}

$("alerts").onsubmit = (e) => {
  e.preventDefault();
  const times = chosen();
  if (!times.days || times.to_min <= times.from_min) return $("alert-note").textContent = t("pick");
  localStorage.alerts = JSON.stringify(times);
  subscribe(times, "saved");
};
// Waiting for one reopening keeps any saved warning times as they are.
$("wait").onclick = () => subscribe(
  { ...(JSON.parse(localStorage.alerts || "null") || { days: "", from_min: 0, to_min: 0 }), wait: true }, "waiting");
$("stop").onclick = async () => {
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  if (sub) {
    await post("api/unsubscribe", { endpoint: sub.endpoint });
    await sub.unsubscribe();
  }
  localStorage.removeItem("alerts");
  $("alert-note").textContent = t("stopped");
};

$("plan").onchange = (e) => { localStorage.plan = e.target.value; if (state) drawPlan(); };
$("q").oninput = $("sort").onchange = drawTrains;
$("type").onchange = () => { history.replaceState(null, "", `#trains/${encodeURIComponent($("type").value)}`); drawTrains(); };
$("lang").value = lang;
$("lang").onchange = () => { localStorage.lang = lang = $("lang").value; drawText(); drawNow(); show(); };
document.onvisibilitychange = () => { if (!document.hidden) load(); };
// Moving focus only: #main in the address would change the view.
document.querySelector(".skip").onclick = (e) => { e.preventDefault(); $("main").focus(); };
window.onhashchange = () => { show(); scrollTo(0, 0); };

drawText();
if ("serviceWorker" in navigator && "PushManager" in window) {
  navigator.serviceWorker.register("sw.js");
} else {
  $("push-off").hidden = false;
  $("alerts").hidden = true;
}
$("headline").textContent = t("loading");
load();
show();
setInterval(() => { if (!document.hidden) load(); }, 30000);
