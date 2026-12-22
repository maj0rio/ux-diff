const $ = (id) => document.getElementById(id);
const data = JSON.parse($("payload").textContent),
  sessions = data.sessions;
const fmt = (n) =>
  n == null ? "—" : n.toLocaleString("ru-RU", { maximumFractionDigits: 2 });
const labels = {
  success: "Успех",
  failed: "Проверка не пройдена",
  time_limit: "Лимит времени",
  step_limit: "Лимит шагов",
  token_limit: "Лимит токенов",
  usage_missing: "Нет usage",
  api_error: "Ошибка API",
  browser_error: "Сбой браузера",
  check_error: "Ошибка проверки",
  done: "Завершить",
  give_up: "Отказ",
  inspect: "Запрос кадра",
  running: "Запущено",
  checkbox: "Флажок",
};
const label = (s) => labels[s] ?? s;
const sum = (rows, k) => rows.reduce((n, r) => n + r[k], 0);
const wins = (rows) => rows.filter((r) => r.status === "success");
const effort = (rows) => {
  const ok = wins(rows);
  return ok.length ? sum(ok, "actions") / ok.length : null;
};
const unique = (k) => [...new Set(sessions.map((s) => s[k]))].sort();
const versions = unique("version"),
  modes = Object.keys(data.modes);
const variant = (v) => (data.variants[v] ? v + " · " + data.variants[v] : v);
function make(parent, tag, text = "", cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  if (cls) el.className = cls;
  if (parent) parent.append(el);
  return el;
}
function link(parent, title, href) {
  const a = make(parent, "a", title);
  a.href = href;
  return a;
}
function table(parent, columns, lines) {
  const table = make(make(parent, "div", "", "scroll"), "table"),
    tr = make(make(table, "thead"), "tr");
  columns.forEach((k) => make(tr, "th", k));
  const body = make(table, "tbody");
  for (const row of lines) {
    const line = make(body, "tr");
    for (const value of row) {
      const cell = make(line, "td");
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
}
// В расход режима добавляем анализ один раз. В число стартов он не входит.
function stats(rows, extras = []) {
  const calls = rows.concat(extras),
    input = sum(calls, "input"),
    output = sum(calls, "output"),
    success = wins(rows).length;
  const incomplete = sum(calls, "missing") > 0 || rows.some((r) => !r.calls);
  return {
    input,
    output,
    total: input + output,
    incomplete,
    success,
    rate: success + "/" + rows.length,
    per: success && !incomplete ? (input + output) / success : null,
  };
}
const modeRows = (m) => sessions.filter((r) => r.mode === m);
const modeStats = (m) => stats(modeRows(m), [data.modes[m].cost]);
const series = stats(
  sessions,
  modes.map((m) => data.modes[m].cost),
);
function metric(value, title) {
  const el = make($("stats"), "div");
  make(el, "strong", value);
  make(el, "span", title);
}
function bar(name, value, max) {
  const row = make($("chart"), "div", "", "measure");
  make(row, "span", name);
  make(row, "b", fmt(value));
  const line = make(make(row, "div", "", "track"), "div");
  line.style.width = (max > 0 ? (100 * value) / max : 0) + "%";
}
function overview() {
  document.title = `${data.name} · UX Diff`;
  $("series").textContent = "Серия / " + data.name;
  $("meta").textContent =
    `${modes.join(" + ")} · профилей: ${unique("profile").length}` +
    (data.queued ? ` · в очереди: ${data.queued}` : "");
  $("goal").textContent = data.goal;
  $("model").textContent =
    `Агент: ${data.model}   /   Аналитик: ${data.analyst}`;
  metric(series.rate, "Подтверждённые успехи");
  metric(fmt(effort(sessions)), "Действий на успешный путь");
  metric(
    fmt(series.total),
    series.incomplete ? "Известный расход" : "Всего токенов",
  );
  metric(fmt(series.per), "Токенов на успех");
  let headline = "Результаты проверки";
  if (modes.length === 2) {
    const a = modeStats("vision"),
      b = modeStats("compact");
    const balanced =
      modeRows("vision").length === modeRows("compact").length &&
      a.success === b.success;
    if (!balanced) headline = "Режимы дали разные результаты";
    if (balanced && a.per > 0 && b.per !== null && !data.queued) {
      const diff = 100 * (b.per / a.per - 1);
      headline =
        diff === 0
          ? "Расход на успех совпал"
          : `Compact: на ${fmt(Math.abs(diff))}% ${diff < 0 ? "меньше" : "больше"} токенов на успех`;
    }
    $("chartTitle").textContent = "Токены на подтверждённый успех";
    for (const m of ["vision", "compact"])
      bar(
        `${m} · ${modeStats(m).rate} успехов`,
        modeStats(m).per,
        Math.max(a.per, b.per),
      );
    link($("chart"), "Расход с учётом анализа →", "#cost");
  } else if (versions.includes("A") && versions.includes("B")) {
    const rows = (v) => sessions.filter((r) => r.version === v),
      a = effort(rows("A")),
      b = effort(rows("B"));
    headline = "Сравнение версий A и B";
    if (a != null && b != null && !data.queued) {
      headline =
        a === b
          ? "Одинаковая длина успешных путей"
          : `Действий на успех: ${fmt(a)} в A и ${fmt(b)} в B`;
    }
    if (series.success < sessions.length)
      headline = `Задачу выполнили ${series.success} из ${sessions.length} агентов`;
    $("chartTitle").textContent = "Действия в успешных сессиях";
    for (const v of ["A", "B"])
      bar(
        `${variant(v)} · ${stats(rows(v)).rate}`,
        effort(rows(v)),
        Math.max(a, b),
      );
    make(
      $("chart"),
      "small",
      "Считаем клики, ввод, прокрутку, выбор из списка и клавиши. Команды «Завершить» и «Запрос кадра» не считаем.",
    );
  } else {
    $("chartTitle").textContent = "Исходы сессий";
    if (sessions.length)
      headline = `Подтверждено: ${series.success} из ${sessions.length}`;
    for (const status of unique("status"))
      bar(
        label(status),
        sessions.filter((r) => r.status === status).length,
        sessions.length,
      );
    if (!sessions.length) make($("chart"), "p", "Браузеры ещё не запускались.");
  }
  $("headline").textContent = headline;
  for (const m of modes) {
    const { decision: d, note } = data.modes[m];
    if (versions.includes("A") && versions.includes("B")) {
      const desc = {
        regression: "Обнаружена регрессия успешности",
        no_signal: "По доле успехов сигнала регрессии нет",
        inconclusive: "Для вывода о регрессии мало данных",
      };
      make(
        $("decision"),
        "p",
        `${m} · ${desc[d.decision]}. ` +
          (d.pairs
            ? `Пар: ${d.pairs}. Δ успехов: ${fmt(100 * d.delta)} п.п. · p = ${d.p.toLocaleString("ru-RU", { maximumSignificantDigits: 4 })}`
            : "Проверьте пары и технические ошибки."),
        d.code === 1 ? "bad" : "",
      );
    }
    if (note) {
      const block = make($("insights"), "article");
      make(block, "span", m, "eyebrow");
      make(block, "p", note.summary);
      link(
        block,
        `Сессия №${note.session} · шаг ${note.step} →`,
        `#s${note.session}-${note.step}`,
      );
    }
  }
  if (!$("insights").children.length)
    make(
      $("insights"),
      "p",
      "Нет сохранённого анализа. Откройте сессию, чтобы вручную проверить маршрут.",
    );
  const groups = new Map();
  for (const r of sessions) {
    let key = JSON.stringify([r.profile, r.mode, r.version]);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r);
  }
  table(
    $("profiles"),
    [
      "Профиль",
      "Режим",
      "Версия",
      "Успехи",
      "Сбои браузера",
      "Действий на успех",
      "Пример",
    ],
    [...groups.values()].map((rows) => {
      const r = rows[0];
      return [
        r.profile,
        r.mode,
        r.version,
        stats(rows).rate,
        rows.filter((x) => x.status === "browser_error").length,
        fmt(effort(rows)),
        link(null, "№" + r.id + " →", "#j" + r.id),
      ];
    }),
  );
  if ($("decision").children.length)
    make(
      $("decision"),
      "small",
      "Порог: от 50 пар, падение ≥ 10 п.п. и p < 0,05. Тест Мак-Немара, одна сторона.",
    );
}
function billing() {
  const row = (name, s) => [
    name,
    fmt(s.input),
    fmt(s.output),
    fmt(s.total),
    s.rate,
    fmt(s.per),
    s.incomplete ? "Пропуск" : "Полные",
  ];
  table(
    $("billing"),
    ["Режим", "Вход", "Выход", "Всего", "Успехи", "На успех", "Данные"],
    [
      ...modes.map((m) => row(m, modeStats(m))),
      ...(modes.length > 1 ? [row("Серия", series)] : []),
    ],
  );
  make(
    $("billing"),
    "p",
    "В итог входят все попытки и анализ. При нуле успехов или неполных данных цена успеха не выводится. Профили заданы вручную.",
  );
  make($("billing"), "h2", "Из чего складывается расход");
  const parts = [];
  for (const m of modes) {
    for (const [role, rows] of [
      ["Агенты", modeRows(m)],
      ["Аналитик", [data.modes[m].cost]],
    ]) {
      const i = sum(rows, "input"),
        o = sum(rows, "output");
      parts.push([
        m + " · " + role,
        sum(rows, "calls"),
        fmt(i),
        fmt(o),
        fmt(i + o),
        sum(rows, "missing"),
      ]);
    }
  }
  table(
    $("billing"),
    ["Источник", "Вызовы", "Вход", "Выход", "Всего", "Нет usage"],
    parts,
  );
  make(
    $("billing"),
    "p",
    "Вызовы прошлых попыток входят в расход исходной сессии. Один старт — одно задание в очереди.",
  );
  link($("billing"), "Расход по каждой сессии →", "#sessions");
}
function list() {
  const q = $("search").value.toLowerCase().trim().replace(/^[№#]/, "");
  const rows = sessions.filter(
    (r) =>
      (!q || r.profile.toLowerCase().includes(q) || String(r.id) === q) &&
      (!$("status").value ||
        (r.status === "success") === ($("status").value === "success")),
  );
  $("found").textContent = "Показано: " + rows.length;
  $("list").replaceChildren();
  table(
    $("list"),
    [
      "Сессия",
      "Профиль",
      "Версия",
      "Режим",
      "Результат",
      "Действия",
      "Вход",
      "Выход",
      "Токены",
    ],
    rows.map((r) => [
      link(null, "№" + r.id + " →", "#j" + r.id),
      r.profile,
      r.version,
      r.mode,
      make(
        null,
        "span",
        label(r.status),
        r.status === "success" ? "ok" : "bad",
      ),
      r.actions,
      fmt(r.input),
      fmt(r.output),
      !r.calls
        ? "Без вызовов"
        : fmt(r.input + r.output) + (r.missing ? " · пропуск" : ""),
    ]),
  );
}
// Группируем целые маршруты: кнопки с одним текстом могут вести в разные места.
function paths() {
  const rows = sessions.filter((r) =>
    ["mode", "profile", "version"].every(
      (k) => !$(k).value || $(k).value === r[k],
    ),
  );
  $("graph").replaceChildren();
  $("evidence").replaceChildren();
  $("count").textContent = "Сессий: " + rows.length;
  transitionTable(rows);
  const paths = new Map();
  for (const r of rows) {
    const key = JSON.stringify([
      r.version,
      r.status,
      r.steps.map((s) => [s.action.action, s.label]),
    ]);
    if (!paths.has(key)) paths.set(key, []);
    paths.get(key).push(r);
  }
  make(
    $("graph"),
    "p",
    "Строка — путь по подписям действий. Выберите шаг или переход для просмотра кадров. Толщина линии показывает частоту.",
    "muted",
  );
  for (const batch of [...paths.values()].sort(
    (a, b) => a[0].version.localeCompare(b[0].version) || b.length - a.length,
  )) {
    const r = batch[0],
      lane = make($("graph"), "div", "", "lane");
    lane.dataset.v = r.version;
    if (batch.length === 1) lane.title = `№${r.id} · ${r.profile} · ${r.mode}`;
    make(lane, "b", r.version + " × " + batch.length);
    const names = [
      "Старт",
      ...r.steps.map((s) => label(s.label)),
      label(r.status),
    ];
    function pick(el, n, title) {
      el.title = title;
      el.setAttribute("aria-label", title);
      el.onclick = () => {
        document
          .querySelectorAll(".lane button")
          .forEach((x) => x.removeAttribute("aria-pressed"));
        el.setAttribute("aria-pressed", "true");
        const box = $("evidence");
        box.replaceChildren();
        make(box, "b", title + " · ");
        batch.forEach((s) =>
          link(
            box,
            "№" + s.id,
            n && n <= r.steps.length ? `#s${s.id}-${n}` : `#j${s.id}`,
          ),
        );
        box.scrollIntoView({ block: "nearest" });
      };
    }
    names.forEach((text, n) => {
      if (n) {
        const edge = make(lane, "button", "", "edge");
        edge.style.setProperty(
          "--weight",
          2 + (9 * batch.length) / rows.length + "px",
        );
        pick(edge, n, `${names[n - 1]} → ${text}`);
      }
      pick(make(lane, "button", text, "node"), n, text);
    });
  }
}
// Повторные клики одной сессии учитываем один раз для каждого перехода.
function transitionTable(rows) {
  const dest = $("transitions");
  dest.replaceChildren();
  const versions = [...new Set(rows.map((r) => r.version))].sort();
  if (!versions.length) return;
  const sources = new Map(),
    edges = new Map();
  for (const row of rows) {
    let from = "Старт";
    for (const s of row.steps) {
      const to = label(s.label),
        key = JSON.stringify([from, to]);
      if (!sources.has(from)) sources.set(from, new Set());
      sources.get(from).add(row);
      if (!edges.has(key)) edges.set(key, new Set());
      edges.get(key).add(row);
      from = to;
    }
  }
  const box = make(dest, "details");
  make(box, "summary", "Частота переходов");
  make(
    box,
    "p",
    "Числитель — сессии с переходом, знаменатель — сессии, в которых встретился исходный шаг. Повторы не удваивают счётчик.",
    "muted",
  );
  table(
    box,
    ["Переход", ...versions.map(variant)],
    [...edges].map(([key, ids]) => {
      const [from, to] = JSON.parse(key);
      return [
        from + " → " + to,
        ...versions.map((v) => {
          const count = (group) =>
            [...group].filter((r) => r.version === v).length;
          const n = count(sources.get(from)),
            k = count(ids);
          return n ? `${k}/${n} · ${fmt((100 * k) / n)}%` : "—";
        }),
      ];
    }),
  );
}
// Кадры шагов сняты до действий. Два последних кадра относятся к проверке.
function inspect(r, n) {
  $("attempt").textContent = `Сессия №${r.id} · ${label(r.status)}`;
  $("about").textContent = `${r.profile} · ${r.mode} · ${r.version}`;
  $("steps").replaceChildren();
  $("logs").replaceChildren();
  const frames = r.steps.map((s) => [
    s.screen,
    `${s.step}. ${label(s.label)}`,
    "До действия · " + JSON.stringify(s.action),
  ]);
  const files = {
    "last.png": "Перед проверкой",
    "check.png": "После перезагрузки",
    "steps.jsonl": "Журнал",
    "calls.jsonl": "Вызовы",
  };
  for (const f of r.files) {
    if (f.endsWith(".png")) frames.push([f, files[f], files[f]]);
    else link($("logs"), files[f], r.folder + "/" + f);
  }
  $("image").hidden = !frames.length;
  $("caption").textContent = "Кадров нет";
  function show(i) {
    const [file, , caption] = frames[i];
    $("image").src = $("original").href = r.folder + "/" + file;
    $("caption").textContent = caption;
    [...$("steps").children].forEach((el, k) => {
      if (i === k) el.setAttribute("aria-current", "step");
      else el.removeAttribute("aria-current");
    });
  }
  frames.forEach(([, name], i) => {
    make($("steps"), "button", name).onclick = () => show(i);
  });
  if (frames.length) show(n > 0 && n <= frames.length ? n - 1 : 0);
  if (!$("viewer").open) $("viewer").showModal();
}
let pane = "overview";
function route() {
  const key = location.hash.slice(1),
    match = key.match(/^[js](\d+)(?:-(\d+))?$/);
  if (match) {
    const row = sessions.find((r) => r.id === Number(match[1]));
    if (row) {
      inspect(row, Number(match[2]));
      return;
    }
  }
  if ($("viewer").open) $("viewer").close();
  pane = ["overview", "paths", "sessions", "cost"].includes(key)
    ? key
    : "overview";
  document
    .querySelectorAll(".pane")
    .forEach((el) => (el.hidden = el.id !== pane));
  document.querySelectorAll("nav a").forEach((a) => {
    if (a.hash === "#" + pane) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  window.scrollTo(0, 0);
}
$("close").onclick = () => $("viewer").close();
$("viewer").onclose = () => {
  if (/^#[js]\d/.test(location.hash))
    history.replaceState(null, "", "#" + pane);
};
for (const k of ["mode", "profile", "version"]) {
  for (const val of unique(k)) $(k).add(new Option(val, val));
  $(k).onchange = paths;
}
$("search").oninput = list;
$("status").onchange = list;
overview();
billing();
list();
paths();
window.onhashchange = route;
route();
