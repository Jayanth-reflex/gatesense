const $ = (id) => document.getElementById(id);
const TWO_HOURS = 7200;
const VIEWS = ["now", "trip", "trains", "facts"];
const PLANS = [0, 5, 10, 15, 20, 30];
let lang = saved.lang in TEXT ? saved.lang : navigator.languages.map((l) => l.slice(0, 2)).find((l) => l in TEXT) || "en";
const OLD_MS = 180000; // older than this, the forecast is no longer shown
const IDLE_MS = 1800000; // after this long without a touch, stop asking: each answer can cost a train request
let state = null;
let problem = "loading"; // why there is no state
let loadedAt = 0;
let touchedAt = Date.now();
let insights = null;

const t = (key, values = {}) => (TEXT[lang][key] ?? "").replace(/\{(\w+)\}/g, (_, k) => values[k]);
const clock = (ts, options = { hour: "numeric", minute: "2-digit" }) =>
  new Intl.DateTimeFormat(`${lang}-IN`, { ...options, timeZone: "Asia/Kolkata" }).format(ts * 1000);
// Hour of the day in IST. 00:00 IST is 18:30 UTC the day before.
const hourName = (h) => clock(h * 3600 - 19800, { hour: "numeric" });
const hours = (a, b) => t("span", { a: hourName(a), b: hourName(b % 24) });
const dayName = (i) => clock((i + 4) * 86400, { weekday: "long" }); // 5 January 1970 was a Monday
const today = () => (new Date(Date.now() + 19800000).getUTCDay() + 6) % 7;
const nowTs = () => state.now + Math.round((Date.now() - loadedAt) / 1000);
const sum = (list) => list.reduce((a, b) => a + b, 0);
const median = (list) => list.sort((a, b) => a - b)[Math.floor(list.length / 2)];
const el = (tag, content, cls) => {
  const e = document.createElement(tag);
  if (content !== undefined) e.append(...[content].flat());
  if (cls) e.className = cls;
  return e;
};
const icon = (name) => {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.setAttribute("class", `mark ${name}`);
  svg.setAttribute("aria-hidden", "true");
  svg.append(use);
  return svg;
};
// The button offers the theme that is not showing.
function drawTheme() {
  const other = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  const sign = icon(other);
  sign.setAttribute("class", "");
  $("theme").value = other;
  $("theme").setAttribute("aria-label", t("mode", { x: t(other) }));
  $("theme").replaceChildren(sign, t(other));
}
const duration = (min) => min < 60 ? t("min", { m: min }) : t("hm", { h: Math.floor(min / 60), m: min % 60 });
const kind = (type) => TEXT[lang][`k_${type}`] || type;
// An opening shorter than our own error is not worth promising, so closures that close together count as one.
const joined = (closures) => closures.reduce((out, c) => {
  const last = out[out.length - 1];
  if (!last || c.shut - last.open >= 300) return [...out, { ...c }];
  Object.assign(last, { open: c.open, live: last.live && c.live, trains: [...last.trains, ...c.trains] });
  return out;
}, []);
// How likely the gate is shut at a time, from the server's minute-by-minute list.
const chance = (at) => state.chance[Math.min(state.chance.length - 1, Math.max(0, Math.round((at - state.asked) / 60)))];
const LIKELY = 0.5;
const POSSIBLE = 0.2;
const usual = (m) => m === null ? t("no_past") : m > 0 ? t("usually", { m }) : t("usually_ok");

// The address holds the open page and its choice, such as #trip/5 or #trains/all.
function route() {
  const [name, arg] = location.hash.slice(1).split("/");
  return { view: VIEWS.includes(name) ? name : "now", arg };
}

const needsState = () => ["now", "trains"].includes(route().view);
const idle = () => Date.now() - touchedAt > IDLE_MS;
// Screen readers read these parts again at every change, so leave them alone when nothing changed.
const say = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };

function press(group, value) {
  for (const b of $(group).children) b.setAttribute("aria-pressed", b.value === String(value));
}

function drawText() {
  document.documentElement.lang = lang;
  for (const e of document.querySelectorAll("[data-t]")) e.textContent = t(e.dataset.t);
  for (const e of document.querySelectorAll("[data-label]")) e.setAttribute("aria-label", t(e.dataset.label));
  press("lang", lang);
  drawTheme();
  const checked = [...document.querySelectorAll("#days input")].map((i) => i.checked);
  $("days").replaceChildren(...TEXT[lang].weekdays.map((name, i) => {
    const box = el("input");
    box.type = "checkbox";
    box.name = "day";
    box.value = i;
    box.checked = checked.length ? checked[i] : i < 5;
    return el("label", [box, name]);
  }));
  const plan = PLANS.includes(+saved.plan) ? +saved.plan : 10;
  $("plan").replaceChildren(...PLANS.map((m) => {
    const box = el("input");
    box.type = "radio";
    box.name = "plan";
    box.value = m;
    box.checked = m === plan;
    return el("label", [box, el("span", m ? t("in_min", { m }) : t("plan_now"))]);
  }));
  $("day").replaceChildren(...TEXT[lang].weekdays.map((name, i) => {
    const b = el("button", name);
    b.type = "button";
    b.value = i;
    return b;
  }));
  if (!$("tell-when").hidden) askWhen();
}

// Gate now
function drawStatus() {
  const { status: s, feed, closures } = state;
  const now = nowTs();
  const current = closures.find((c) => c.shut <= now && now < c.open);
  const next = closures.find((c) => c.shut > now);
  const name = s.state === "no_train_due" && current ? "likely_shut" // a short opening inside a joined closure
    : s.state === "likely_shut" && !current ? (feed.ok ? "no_train_due" : "not_sure") // it ended since the last answer
    : s.state;
  const p = chance(now);
  const soon = name === "no_train_due" && (p >= POSSIBLE || next && next.shut - now <= 300);
  const [look, title] = soon ? ["maybe", "s_soon"] : name === "likely_shut" && (p < LIKELY || !feed.ok) ? ["maybe", "s_maybe"] : {
    shut: ["shut", "s_shut_seen"], open: ["open", "s_open_seen"], likely_shut: ["shut", "s_shut"],
    no_train_due: ["open", "s_open"], not_sure: ["unknown", "s_unknown"],
  }[name];
  const until = name === "likely_shut" || look === "shut" ? current?.open : look !== "unknown" && feed.ok && !current ? next?.shut : undefined;
  $("status").dataset.look = look;
  say("headline", t(title));
  $("lead").textContent = until ? t(current ? "should_open" : "next_shut") : "";
  $("count").replaceChildren(...until ? [el("strong", duration(Math.max(1, Math.round((until - now) / 60)))), el("span", t("at_time", { t: clock(until) }))] : []);
  $("basis").textContent = s.people
    ? t("seen_by", { n: s.people > 1 ? t("people", { n: s.people }) : t("person"), m: Math.round((now - s.reported_at) / 60) })
    : look === "unknown" ? t("b_none") : look === "shut" || title === "s_maybe" ? t(current?.live ? "b_live" : "b_table") : t("b_goods");
}

function drawPlan() {
  const { closures, feed, status } = state;
  const wait = +document.querySelector("#plan input:checked").value;
  const at = nowTs() + wait * 60;
  const hit = closures.find((c) => c.shut <= at && at < c.open);
  const p = chance(at);
  const next = closures.find((c) => c.shut > at);
  // What people see at the gate now counts more than the forecast.
  const [look, title, note] = wait <= 5 && status.state === "shut" && !hit ? ["shut", t("s_shut_seen"), t("a_seen_shut")]
    : wait <= 5 && status.state === "open" && hit ? ["maybe", t("a_maybe", { t: clock(at) }), t("a_maybe_why")]
    : !feed.ok && !hit ? ["unknown", t("s_unknown"), t("b_none")]
    : hit && feed.ok && p >= LIKELY ? ["shut", t("a_shut", { t: clock(at) }), t("a_shut_wait", { t: clock(hit.open) })]
    : hit || p >= POSSIBLE ? ["maybe", t("a_maybe", { t: clock(at) }), t("a_maybe_why")]
    : ["open", t("a_open", { t: clock(at) }), next ? t("a_open_next", { t: clock(next.shut) }) : t("a_open_long")];
  const seen = wait <= 5 && ["shut", "open"].includes(status.state);
  answer(look, title, feed.ok && !seen ? `${note} ${t("a_chance", { n: Math.round(p * 10) || t("under_1") })}` : note);
}

function answer(look, title, note) {
  if ($("verdict").textContent === `${title} ${note}`) return;
  $("verdict").replaceChildren(icon(look === "unknown" ? "maybe" : look), el("p", [el("strong", title), " ", note]));
}

function drawTimes() {
  const { closures, feed, status } = state;
  const now = nowTs();
  const rows = [];
  let from = now;
  for (const c of closures.filter((c) => c.open > now)) {
    if (c.shut - from >= 60) rows.push({ from, to: c.shut });
    if (c.shut >= now + TWO_HOURS) break;
    rows.push({ from: Math.max(c.shut, now), to: c.open, trains: c.trains, live: c.live });
    from = c.open;
  }
  if (!rows.length || rows[rows.length - 1].trains) rows.push({ from });
  // A report that disagrees with the forecast changes the first row, so the page never says two things.
  const odd = rows[0]?.from === now && status.state === (rows[0].trains ? "open" : "shut") ? rows[0] : null;
  const free = rows.filter((r) => r !== odd && !r.trains && r.to - r.from >= 600 && r.from < now + TWO_HOURS)
    .sort((a, b) => (b.to - b.from) - (a.to - a.from))[0] || rows.find((r) => r !== odd && !r.to);
  const whenText = (r) => !r.to ? t("from_on", { a: clock(r.from) }) : r.from === now ? t("now_to", { b: clock(r.to) }) : t("span", { a: clock(r.from), b: clock(r.to) });
  const items = rows.map((r) => {
    const text = el("div", [el("b", r === odd && !r.trains ? t("plan_now") : whenText(r)),
      el("p", t(r.trains ? "t_shut" : "t_open") + (r.to ? ` ${t("for_min", { d: duration(Math.max(1, Math.round((r.to - r.from) / 60))) })}` : ""))]);
    if (r === odd) text.lastChild.textContent = t(r.trains ? "s_soon" : "s_shut_seen");
    if (r.trains) text.append(el("small", r.trains.map((x) => x.replace(" ", "\u00a0")).join(", ")), el("small", t(r.live ? "tag_live" : "tag_table")));
    return el("li", [icon(r === odd ? (r.trains ? "maybe" : "shut") : r.trains ? "shut" : "open"), text]);
  });
  $("best").replaceChildren(...feed.ok && free ? [el("span", t("best")), el("strong", whenText(free))] : []);
  // Without live data the timetable can still say when a train is due, but not that the gate is open.
  const due = items.filter((_, i) => rows[i].trains).slice(0, 4);
  $("times").replaceChildren(...feed.ok ? items.slice(0, 4) : due.length ? due : [el("li", el("p", t("b_none")))]);
  $("times-later").replaceChildren(...items.slice(4));
  $("times-more").hidden = !feed.ok || items.length <= 4;
  $("updated").textContent = feed.updated ? t("updated", { t: clock(feed.updated) }) : "";
}

function drawNow() {
  // An old answer must not stay on screen looking current.
  if (state && Date.now() - loadedAt > OLD_MS) [state, problem] = [null, idle() ? "b_idle" : "b_offline"];
  if (!state) {
    const wait = problem === "loading";
    $("status").dataset.look = wait ? "wait" : "unknown";
    say("headline", t(wait ? "loading" : "s_unknown"));
    $("basis").textContent = wait ? "" : t(problem);
    for (const id of ["lead", "count", "best", "times", "times-later", "updated"]) $(id).replaceChildren();
    $("times-more").hidden = true;
    if (!wait) answer("unknown", t("s_unknown"), t(problem));
    return;
  }
  drawStatus();
  drawPlan();
  drawTimes();
}

let asking = 0;
async function load(fresh) {
  const id = ++asking;
  let r = null;
  try {
    r = await fetch(fresh ? `api/state?fresh=${Date.now()}` : "api/state", { signal: AbortSignal.timeout(10000) });
    if (!r.ok) throw new Error(r.status);
    const next = await r.json();
    if (!fresh && state && next.now <= state.asked) return; // a saved copy, no newer than the answer on screen
    state = next;
    state.closures = joined(state.closures);
    state.asked = state.now;
    state.now += Number(r.headers.get("age")); // a saved copy can be some seconds old
    loadedAt = Date.now();
    $("alert-section").hidden = !state.push_key;
  } catch {
    if (id !== asking) return; // a newer request decides
    state = null;
    problem = r ? "b_none" : "b_offline";
  }
  drawNow();
  if (route().view === "trains") show();
}

// My trip
const block = (minutes, a, b) => Math.round(sum(minutes.slice(a * 6, b * 6)) / (b - a));
const total = (d) => Math.round(sum(d.minutes));

function drawTrip() {
  const { week, unscheduled } = insights;
  if ($("trip").value) {
    const [h, m] = $("trip").value.split(":");
    const at = h * 6 + Math.floor(m / 10);
    // Minutes shut in the half hour around a 10-minute slot, wrapping past midnight.
    const shut = (d, slot) => Math.round(sum([-1, 0, 1].map((i) => d.minutes[(slot + i + 144) % 144])));
    const groups = new Map(); // days with the same answer share one row
    week.forEach((d, i) => {
      let best = at;
      for (const step of [1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6]) {
        if (shut(d, at + step) < shut(d, best)) best = at + step;
      }
      const m = shut(d, at);
      const look = m <= 5 ? "open" : m <= 12 ? "maybe" : "shut";
      const better = m - shut(d, best) >= 3 ? clock(((best + 144) % 144) * 600 - 19800) : "";
      const key = [m, better].join();
      groups.set(key, { look, m, better, days: [...groups.get(key)?.days || [], i] });
    });
    $("trip-days").replaceChildren(...[...groups.values()].map(({ look, m, better, days }) => {
      const names = days.length === 7 ? t("every_day") : days.length === 1 ? dayName(days[0]) : days.map((i) => TEXT[lang].weekdays[i]).join(", ");
      const text = el("div", [el("b", names), el("p", t({ open: "d_open", maybe: "d_some", shut: "d_shut" }[look])), ...m ? [el("small", t("d_of", { m }))] : []]);
      if (better) text.append(el("span", t("d_try", { t: better }), "tag"));
      return el("li", [icon(look), text]);
    }));
  }
  const picked = week[route().arg] ? Number(route().arg) : today();
  const d = week[picked];
  press("day", picked);
  const quiet = [...d.gaps].sort((a, b) => (b.to - b.from) - (a.to - a.from))[0];
  $("day-facts").replaceChildren(el("li", t("f_times", { n: d.closures })), el("li", t("f_total", { d: duration(total(d)) })),
    ...quiet ? [el("li", t("f_quiet", { a: clock(quiet.from), b: clock(quiet.to) }))] : []);
  const byHour = (step) => [...Array(24 / step)].map((_, i) => {
    const m = block(d.minutes, i * step, i * step + step);
    return [hours(i * step, i * step + step), m, t(step === 1 ? "min" : "min_hour", { m }), step === 1 && unscheduled[i] ? t("x_goods", { h: hourName(i), d: unscheduled[i] }) : ""];
  });
  bars($("day-blocks"), byHour(3), 60);
  bars($("day-hours"), byHour(1), 60);
}

function bars(list, rows, most = Math.max(...rows.map((r) => r[1]), 1)) {
  list.replaceChildren(...rows.map(([label, value, shown, note]) => {
    const fill = el("i");
    fill.style.width = `${Math.max(0, value) / most * 100}%`;
    return el("li", [el("span", label), el("span", shown), el("div", fill), ...note ? [el("small", note)] : []]);
  }));
  return list;
}

// Trains
function drawTrains() {
  const everything = route().arg === "all";
  press("which", everything ? "all" : "");
  $("filters").hidden = !everything;
  const live = new Map((state?.trains || []).map((x) => [x.number, x]));
  let list = insights.trains;
  if (everything) {
    const words = $("q").value.toLowerCase().trim();
    list = list.filter((x) => (!$("type").value || x.type === $("type").value)
      && [x.number, x.name, x.source, x.destination, kind(x.type)].join(" ").toLowerCase().includes(words));
  } else {
    const known = new Map(list.map((x) => [x.number, x]));
    list = [...live.values()].filter((x) => known.has(x.number)).map((x) => known.get(x.number));
  }
  $("train-count").textContent = list.length ? t("count", { n: list.length }) : t(everything ? "no_match" : state ? "none_coming" : problem);
  // The list is drawn again every minute. Keep what the visitor opened, and their place.
  const open = new Set([...$("trains").querySelectorAll("details[open]")].map((d) => d.dataset.number));
  const at = $("trains").contains(document.activeElement) && document.activeElement.parentElement.dataset.number;
  $("trains").replaceChildren(...list.map((x) => {
    const [h, m] = x.dep.split(":");
    const run = live.get(x.number);
    const days = x.days.length === 7 ? t("daily") : t("runs", { d: [...x.days].map((d) => TEXT[lang].weekdays[d]).join(", ") });
    const facts = [x.name, t(x.halt ? "stops" : "passes"), days, usual(x.usual)];
    if (x.on_time !== null) facts.push(t("share", { p: Math.round(x.on_time) }));
    const time = everything || !run ? h * 3600 + m * 60 - 19800 : run.dep;
    const head = el("summary", [el("b", clock(time)), el("span", `${x.source} → ${x.destination}`), el("small", t("no", { n: x.number, x: kind(x.type) }))]);
    if (run) {
      const how = !run.live ? t(state.feed.ok ? "not_started" : "tag_table")
        : `${t("on_way")}, ${run.delay > 0 ? t("late", { m: run.delay }) : run.delay < 0 ? t("early", { m: -run.delay }) : t("on_time")}`;
      head.append(el("span", how, !run.live ? "tag plain" : run.delay > 10 ? "tag late" : "tag"));
    } else {
      head.append(el("small", usual(x.usual)));
    }
    const details = el("details", [head, el("ul", facts.map((f) => el("li", f)))]);
    details.dataset.number = x.number;
    details.open = open.has(x.number);
    return el("li", details);
  }));
  if (at) $("trains").querySelector(`[data-number="${at}"] summary`)?.focus();
}

// Questions
function drawFacts() {
  const { trains, errors, week, past_days: past, accuracy: taps, unscheduled, patterns } = insights;
  const known = trains.filter((x) => x.usual !== null);
  const middle = known.length ? median(known.map((x) => x.usual)) : 0;
  const min = (m) => t("min", { m });
  const groups = (key) => {
    const out = {};
    for (const x of known) (out[key(x)] ??= []).push(x.usual);
    return Object.entries(out).map(([k, list]) => [k, median(list), min(median(list))]);
  };
  const most = (rows) => [...rows].sort((a, b) => b[1] - a[1]);
  const list = (rows, max) => bars(el("ul", undefined, "bars"), rows, max);
  const facts = [];
  const add = (question, reply, ...more) => {
    const section = el("section", [el("h3", t(question)), el("p", reply)]);
    if (more.length) {
      const summary = el("summary", t("more"));
      summary.setAttribute("aria-label", `${t("more")}: ${t(question)}`);
      section.append(el("details", [summary, ...more]));
    }
    facts.push(section);
  };

  const { live, timetable } = errors;
  const checked = [];
  const enough = Math.min(live.n, timetable.n) >= 5;
  if (enough) checked.push(el("p", t("x_trust", { a: live.within_10, b: live.n, c: timetable.within_10, d: timetable.n })));
  if (taps.taps) checked.push(el("p", t("x_taps", { c: taps.close, n: taps.taps })));
  add("q_trust", enough ? t("r_trust", { a: live.typical, b: timetable.typical }) : t("r_trust_none"), ...checked);

  const last = past.find((d) => d.late !== null);
  const table = el("table", [el("thead", el("tr", ["day", "seen", "typical", "very", "cancelled"].map((k) => {
    const th = el("th", t(k));
    th.scope = "col";
    return th;
  }))), el("tbody", past.map((d) => {
    const th = el("th", clock(d.start, { weekday: "short", day: "numeric", month: "short" }));
    th.scope = "row";
    return el("tr", [th, ...[d.seen, d.late === null ? "-" : min(d.late), d.very_late, d.cancelled].map((v) => el("td", String(v)))]);
  }))]);
  const scroll = el("div", table, "scroll");
  scroll.tabIndex = 0;
  scroll.setAttribute("role", "region");
  scroll.setAttribute("aria-label", t("q_late"));
  add("q_late", last ? t("r_late", { d: clock(last.start, { weekday: "long" }), m: last.late, u: middle }) : t("r_late_none"), ...last ? [scroll] : []);

  const days = week.map((d, i) => [dayName(i), total(d), duration(total(d))]);
  const [worst, best] = [most(days)[0], most(days)[6]];
  add("q_day", t("r_day", { a: worst[0], x: worst[2], b: best[0], y: best[2] }), list(days));

  // Patterns in the recorded runs. Each group: n trains on some days, how many were much later than usual.
  const { weekday, holiday, ordinary, rain, dry, days: ran } = patterns;
  const recorded = sum(weekday.map((g) => g.n));
  if (recorded) {
    const row = (name, g) => [name, g.n ? g.late / g.n : 0, g.n ? t("late_of", { a: g.late, n: g.n }) : t("none_yet")];
    const much = () => el("p", t("x_much", { n: recorded }));
    const bad = weekday.map((g, i) => g.clear > 0 ? dayName(i) : "").filter(Boolean);
    add("q_week", bad.length ? t("r_week", { d: bad.join(", ") }) : t("r_week_none", { n: Math.round(sum(weekday.map((g) => g.late)) / recorded * 10) }),
      much(), list(weekday.map((g, i) => row(dayName(i), g)), 1));
    const why = [[holiday, "r_holiday"], [rain, "r_rain"]].filter(([g]) => g.clear > 0).map(([, k]) => t(k));
    add("q_holiday", why.length ? why.join(" ") : t(Math.min(holiday.days, rain.days) < 8 ? "r_holiday_few" : "r_holiday_none", { h: holiday.days, r: rain.days }),
      much(), list([row(t("holidays"), holiday), row(t("ordinary"), ordinary), row(t("rainy"), rain), row(t("dry"), dry)], 1));
    if (ran.length) {
      const date = (d) => clock(Date.parse(d.day) / 1000, { weekday: "short", day: "numeric", month: "short" });
      const notes = (d) => [date(d), d.holiday, d.rain && t("rainy")].filter(Boolean).join(", ");
      const top = [...ran].sort((a, b) => b.late / b.n - a.late / a.n)[0];
      add("q_worst", t("r_worst", { d: date(top), a: top.late, n: top.n }), much(), list(ran.map((d) => row(notes(d), d)), 1));
    }
  }

  const times = [...Array(8)].map((_, i) => {
    const m = Math.round(sum(week.map((d) => block(d.minutes, i * 3, i * 3 + 3))) / 7);
    return [hours(i * 3, i * 3 + 3), m, t("min_hour", { m })];
  });
  add("q_time", t("r_time", { a: most(times)[0][0], m: most(times)[0][1] }), list(times, 60));

  const perWeek = {};
  for (const x of trains) perWeek[kind(x.type)] = (perWeek[kind(x.type)] || 0) + x.days.length;
  const kinds = most(Object.entries(perWeek).map(([k, n]) => [k, n, t("a_week", { n })]));
  add("q_kinds", t("r_kinds", { a: kinds[0][0], n: kinds[0][1] }), list(kinds));

  if (known.length) {
    const ranked = most(known.map((x) => [`${x.number} ${x.name}`, x.usual, min(x.usual)]));
    add("q_who", t("r_who", { a: ranked[0][0], m: ranked[0][1] }),
      el("h4", t("most_late")), list(ranked.slice(0, 5)), el("h4", t("least_late")), list(ranked.slice(-5).reverse(), ranked[0][1]),
      el("h4", t("by_kind")), list(most(groups((x) => kind(x.type)))));
    const when = groups((x) => Math.floor(parseInt(x.dep) / 3)).map(([k, ...rest]) => [hours(k * 3, k * 3 + 3), ...rest]);
    add("q_when", t("r_when", { a: most(when)[0][0], m: most(when)[0][1] }), list(when));
    const steps = [[-Infinity, 10, t("under", { m: 10 })], [10, 20, min("10 - 19")], [20, 30, min("20 - 29")], [30, 60, min("30 - 59")], [60, Infinity, min("60+")]];
    add("q_how", t("r_how", { m: middle }), list(steps.map(([from, to, label]) => {
      const n = known.filter((x) => x.usual >= from && x.usual < to).length;
      return [label, n, t("trains_n", { n })];
    })));
  }
  const goods = Object.entries(unscheduled).map(([h, d]) => el("p", t("x_goods", { h: hourName(h), d })));
  add("q_goods", t("r_goods"), ...goods);
  const link = (text, href) => Object.assign(el("a", text), { href });
  add("q_from", t("r_from"), el("p", [t("x_from"), " ", link("Open-Meteo", "https://open-meteo.com/"), ", ",
    link("IIT Kharagpur", "https://github.com/KoyenaChowdhury/RSTGCN")]));
  $("facts").replaceChildren(...facts);
}

let asked = null; // one request for the insights, however many views wait for it
const getInsights = () => asked ??= fetch("api/insights", { signal: AbortSignal.timeout(20000) })
  .then((r) => r.ok ? r.json() : null).catch(() => null)
  .then((data) => { if (!data?.trains.length) asked = null; return asked && data; });

async function show() {
  const { view } = route();
  document.title = `${t(`nav_${view}`)} - ${t("title")}`;
  for (const v of VIEWS) $(`view-${v}`).hidden = v !== view;
  for (const a of document.querySelectorAll("#nav a")) {
    if (a.hash === `#${view}`) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  $("load-note").textContent = "";
  if (view === "now") return drawNow();
  if (!insights) {
    $("load-note").textContent = t("loading");
    $(`view-${view}`).hidden = true; // its buttons need the data
    insights = await getInsights();
    if (route().view !== view) return;
    if (!insights) return $("load-note").textContent = t("load_failed");
    return show();
  }
  if (view === "trains" && $("type").lang !== lang) {
    $("type").lang = lang;
    const type = $("type").value;
    $("type").replaceChildren(new Option(t("all"), ""), ...[...new Set(insights.trains.map((x) => x.type))].map((x) => new Option(kind(x), x)));
    $("type").value = type;
  }
  ({ trip: drawTrip, trains: drawTrains, facts: drawFacts })[view]();
}

const go = (hash) => { history.replaceState(null, "", hash); show(); };

// Telling others: first what they see, then whether it just happened.
let seeing = "";
function askWhen() {
  $("tell-ask").textContent = t(`ask_${seeing}`);
  const [yes, no] = $("tell-when").querySelectorAll("button");
  yes.textContent = t("yes_now");
  no.textContent = t("no_before");
}
for (const b of $("tell-what").children) {
  b.onclick = () => {
    seeing = b.value;
    press("tell-what", seeing);
    $("thanks").textContent = "";
    $("tell-when").hidden = false;
    askWhen();
    $("tell-when").querySelector("button").focus();
  };
}
for (const b of $("tell-when").querySelectorAll("button")) {
  b.onclick = async () => {
    const buttons = $("tell-when").querySelectorAll("button");
    for (const x of buttons) x.disabled = true;
    const just = { shut: "just_shut", open: "just_opened" }[seeing];
    const r = await post("api/report", { kind: b.value === "just" ? just : seeing });
    for (const x of buttons) x.disabled = false;
    $("tell-when").hidden = true;
    press("tell-what", "");
    const open = seeing === "open";
    if (r?.ok) await load(true);
    // "Open" needs two people, so the first one must not be told that others see it.
    $("thanks").textContent = t(r?.ok ? (open && state?.status.state !== "open" ? "thanks_open" : "thanks") : r?.status === 429 ? "too_soon" : "failed");
  };
}

const post = (url, body) => fetch(url, {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  signal: AbortSignal.timeout(10000),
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
  saved.alerts = JSON.stringify(times);
  subscribe(times, "saved");
};
// Waiting for one reopening keeps any saved warning times as they are.
$("wait").onclick = () => subscribe(
  { ...(JSON.parse(saved.alerts || "null") || { days: "", from_min: 0, to_min: 0 }), wait: true }, "waiting");
$("stop").onclick = async () => {
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  if (sub) {
    await post("api/unsubscribe", { endpoint: sub.endpoint });
    await sub.unsubscribe();
  }
  delete saved.alerts;
  $("alert-note").textContent = t("stopped");
};

$("plan").onchange = (e) => { saved.plan = e.target.value; if (state) drawPlan(); };
$("trip").value = saved.trip || "09:00";
$("trip").onchange = () => { saved.trip = $("trip").value; drawTrip(); };
for (const [id, step] of [["earlier", -10], ["later", 10]]) {
  $(id).onclick = () => {
    $("trip").value ||= "09:00"; // it can be cleared
    const at = (minutes("trip") + step + 1440) % 1440;
    $("trip").value = [Math.floor(at / 60), at % 60].map((n) => String(n).padStart(2, "0")).join(":");
    $("trip").onchange();
  };
}
$("day").onclick = (e) => { if (e.target.value) go(`#trip/${e.target.value}`); };
$("which").onclick = (e) => { if (e.target.type) go(e.target.value ? "#trains/all" : "#trains"); };
$("q").oninput = $("type").onchange = drawTrains;
$("lang").onclick = (e) => { if (e.target.value) { saved.lang = lang = e.target.value; drawText(); drawNow(); if (route().view !== "now") show(); } };
$("theme").onclick = () => {
  // Going back to the device's own theme also goes back to following it.
  if ($("theme").value === deviceTheme()) delete saved.theme;
  else saved.theme = $("theme").value;
  setTheme();
  drawTheme();
};
deviceDark.onchange = () => { setTheme(); drawTheme(); };
const refresh = () => { if (needsState()) load(); };
function touched() {
  const was = idle();
  touchedAt = Date.now();
  if (was) refresh();
}
for (const type of ["pointerdown", "keydown", "scroll"]) addEventListener(type, touched, { passive: true });
document.onvisibilitychange = () => {
  if (document.hidden) return;
  touchedAt = Date.now();
  drawNow();
  if (Date.now() - loadedAt > 15000) refresh();
};
// Moving focus only: #main in the address would change the page.
document.querySelector(".skip").onclick = (e) => { e.preventDefault(); $("main").focus(); };
window.onhashchange = () => {
  if (Date.now() - loadedAt > 60000) refresh();
  show();
  scrollTo(0, 0);
};

drawText();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
if (!("serviceWorker" in navigator && "PushManager" in window)) {
  $("push-off").hidden = false;
  $("alerts").hidden = true;
}
refresh();
show();
setInterval(() => {
  if (document.hidden || idle()) return;
  if (needsState()) load();
  else if (!insights) show(); // it failed before
}, 60000);
setInterval(() => { if (route().view === "now") drawNow(); }, 15000);
