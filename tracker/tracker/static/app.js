const $ = (id) => document.getElementById(id);
const TWO_HOURS = 7200;
let lang = localStorage.lang || "en";
let state = null;

const t = (key, values = {}) => TEXT[lang][key].replace(/\{(\w+)\}/g, (_, k) => values[k]);
const clock = (ts) => new Date(ts * 1000).toLocaleTimeString("en-IN",
  { hour: "numeric", minute: "2-digit", timeZone: "Asia/Kolkata" });
const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};

function drawText() {
  document.documentElement.lang = lang;
  document.title = t("title");
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = t(e.dataset.t);
  const checked = [...document.querySelectorAll("#days input")].map((i) => i.checked);
  $("days").replaceChildren(...TEXT[lang].weekdays.map((name, i) => {
    const label = el("label");
    const box = el("input");
    box.type = "checkbox";
    box.value = i;
    box.checked = checked.length ? checked[i] : i < 5;
    label.append(box, name);
    return label;
  }));
  const day = $("day").value || String((new Date(Date.now() + 19800000).getUTCDay() + 6) % 7);
  $("day").replaceChildren(...TEXT[lang].weekdays.map((name, i) => new Option(name, i)));
  $("day").value = day;
}

function drawStatus() {
  const { status: s, feed, closures, now } = state;
  const current = closures.find((c) => c.shut <= now);
  const next = closures.find((c) => c.shut > now);
  $("status").dataset.state = s.state;
  $("headline").textContent = t(s.state);
  $("basis").textContent = {
    shut: reported, open: reported,
    likely_shut: () => t(current.live ? "by_live" : "by_timetable"),
    no_train_due: () => t("goods"),
    not_sure: () => t("no_feed"),
  }[s.state]();
  const shut = s.state === "shut" || s.state === "likely_shut";
  $("next").textContent = shut && current ? t("until", { t: clock(current.open) })
    : !shut && next && feed.ok ? t("next", { t: clock(next.shut) }) : "";
  $("updated").textContent = feed.updated ? t("updated", { t: clock(feed.updated) }) : "";

  function reported() {
    const who = s.people > 1 ? t("people", { n: s.people }) : t("person");
    return t("by_people", { n: who, m: Math.round((now - s.reported_at) / 60) });
  }
}

function drawClosures() {
  const { closures, now, feed } = state;
  const end = now + TWO_HOURS;
  const soon = closures.filter((c) => c.shut < end);
  $("strip").replaceChildren(...soon.map((c) => {
    const bar = el("i", undefined, c.live ? "" : "guess");
    const from = Math.max(c.shut, now);
    bar.style.left = `${(from - now) / TWO_HOURS * 100}%`;
    bar.style.width = `${(Math.min(c.open, end) - from) / TWO_HOURS * 100}%`;
    return bar;
  }));
  $("ticks").replaceChildren(...[0, 1, 2, 3, 4].map((i) => el("span", clock(now + i * 1800))));
  $("closures").replaceChildren(...soon.map((c) => {
    const li = el("li", t("range", { a: clock(c.shut - c.spread), b: clock(c.shut + c.spread), c: clock(c.open) }));
    li.append(el("br"), el("small", `${c.trains.join(", ")} (${t(c.live ? "live" : "timetable")})`));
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

function drawTrains() {
  const late = (m) => m === null ? "" : m > 0 ? t("min", { m }) : t("on_time");
  $("trains").replaceChildren(...state.trains.map((x) => {
    const row = el("tr");
    row.append(el("td", `${x.number} ${x.name}`), el("td", clock(x.dep)), el("td", late(x.delay)), el("td", late(x.usual)));
    return row;
  }));
  const a = state.accuracy;
  $("accuracy").textContent = a.taps ? t("accuracy", { c: a.close, n: a.taps }) : t("accuracy_none");
}

function draw() {
  if (!state) return;
  drawStatus();
  drawClosures();
  drawTrains();
}

async function load() {
  try {
    const r = await fetch("api/state");
    if (!r.ok) throw new Error(r.status);
    state = await r.json();
    $("alert-section").hidden = !state.push_key;
    draw();
  } catch {
    // An old answer must not stay on screen looking current.
    state = null;
    $("status").dataset.state = "not_sure";
    $("headline").textContent = t("not_sure");
    $("basis").textContent = t("offline");
    $("next").textContent = $("updated").textContent = "";
    for (const id of ["strip", "ticks", "closures", "trains"]) $(id).replaceChildren();
    $("gaps").textContent = t("unknown_closures");
  }
}

async function loadPattern() {
  const r = await fetch(`api/pattern?day=${$("day").value}`).catch(() => null);
  if (!r?.ok) return $("hours").replaceChildren();
  const { hours } = await r.json();
  $("hours").replaceChildren(...hours.flatMap((h, i) => {
    if (!h.closures && !h.minutes && !h.unscheduled_days) return [];
    const li = el("li");
    const bar = el("span", undefined, "bar");
    const fill = el("i");
    fill.style.width = `${h.minutes / 60 * 100}%`;
    bar.append(fill);
    // 00:00 IST is 18:30 UTC the day before.
    li.append(el("span", clock(i * 3600 - 19800)), bar, el("span", t("minutes", { m: h.minutes })));
    const notes = [t("hour_line", { n: h.closures })];
    if (h.unscheduled_days) notes.push(t("extra", { d: h.unscheduled_days }));
    li.append(el("small", notes.join(". ")));
    return [li];
  }));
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

$("lang").value = lang;
$("lang").onchange = () => { localStorage.lang = lang = $("lang").value; drawText(); draw(); loadPattern(); };
$("day").onchange = loadPattern;
document.onvisibilitychange = () => { if (!document.hidden) load(); };

drawText();
if ("serviceWorker" in navigator && "PushManager" in window) {
  navigator.serviceWorker.register("sw.js");
} else {
  $("push-off").hidden = false;
  $("alerts").hidden = true;
}
$("headline").textContent = "...";
load().then(loadPattern);
setInterval(() => { if (!document.hidden) load(); }, 30000);
