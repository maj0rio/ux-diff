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
  modes = ["vision", "compact"].filter((m) => data.modes[m]);
const modeName = (m) => (m === "vision" ? "Vision" : "Compact");
const known = (value, partial) =>
  partial ? (value ? `≥ ${fmt(value)}` : "Нет данных") : fmt(value);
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
  const missing = sum(calls, "missing");
  const noCalls = rows.filter((r) => !r.calls).length;
  const incomplete = missing > 0 || noCalls > 0;
  return {
    missing,
    noCalls,
    input,
    output,
    total: input + output,
    incomplete,
    success,
    rate: rows.length ? `${success}/${rows.length}` : "Нет сессий",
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
function bar(name, value, max, caption = "", partial = false, rows = []) {
  const row = make($("chart"), "div", "", "measure");
  make(row, "span", name);
  make(
    row,
    "b",
    value === null && !partial ? "Нет успехов" : known(value, partial),
  );
  if (value > 0 && max > 0) {
    const line = make(make(row, "div", "", "track"), "div");
    line.style.width = (100 * value) / max + "%";
  }
  if (rows.length) {
    const result = make(row, "div", "", "result");
    make(result, "span", `Успехи: ${stats(rows).rate}`);
    // Каждое деление открывает конкретную сессию, а не усреднённый путь.
    if (rows.length <= 60) {
      const strip = make(result, "div", "", "strip");
      for (const r of rows) {
        const a = link(strip, "", `#j${r.id}`);
        a.className =
          r.status === "success"
            ? "ok"
            : r.status === "running"
              ? "muted"
              : "bad";
        a.title = `Сессия №${r.id} · ${r.profile} · ${label(r.status)}`;
        a.setAttribute("aria-label", a.title);
      }
    }
  }
  if (caption) make(row, "small", caption);
}

function tokenChart(vision, compact) {
  // Обе шкалы всегда показывают одну метрику. Неизвестная цена не равна нулю.
  const perSuccess = vision.per !== null && compact.per !== null;
  $("chartTitle").textContent = perSuccess
    ? "Токены на подтверждённый успех"
    : series.incomplete
      ? "Известный расход токенов"
      : "Всего токенов по режимам";
  const amount = (s) =>
    perSuccess ? s.per : s.incomplete && !s.total ? null : s.total;
  const max = Math.max(amount(vision), amount(compact));
  for (const [mode, s] of [
    ["vision", vision],
    ["compact", compact],
  ]) {
    const rows = modeRows(mode);
    if (!rows.length) continue;
    const notes = [];
    if (!perSuccess) {
      if (s.missing) notes.push(`Вызовов без статистики: ${s.missing}`);
      if (s.noCalls) notes.push(`Сессий без вызовов: ${s.noCalls}`);
      if (s.per !== null) notes.push(`На успех: ${fmt(s.per)}`);
    }
    bar(modeName(mode), amount(s), max, notes.join(" · "), s.incomplete, rows);
  }
  if (!perSuccess && modeRows("vision").length && modeRows("compact").length)
    make(
      $("chart"),
      "p",
      series.incomplete
        ? "Статистика неполная. Знак ≥ показывает минимальный расход с учётом повторов и анализа."
        : "Для сравнения нужны успешные сессии в обоих режимах.",
      "muted",
    );
  link($("chart"), "Расход по источникам →", "#cost");
}
function insight(m, note) {
  const block = make($("insights"), "article");
  const r = sessions.find((r) => r.id === note.session && r.mode === m);
  const step = r?.steps.find((s) => s.step === note.step);
  const text = make(block, "div");
  make(text, "h3", modeName(m));
  make(text, "p", note.summary);
  if (!step) return;
  const href = `#s${r.id}-${step.step}`;
  link(text, `Сессия №${r.id} · шаг ${step.step} →`, href);
  if (!r.folder || !step.screen) return;
  const frame = link(block, "", href);
  frame.className = "preview";
  const img = make(frame, "img");
  img.alt = `Перед шагом ${step.step}: ${label(step.label)}`;
  img.onerror = () => frame.remove();
  img.src = `${r.folder}/${step.screen}`;
  make(frame, "span", `${step.step}. ${label(step.label)}`);
}
function overview() {
  document.title = `${data.name} · UX Diff`;
  $("series").textContent = data.name;
  $("meta").textContent = [
    modes.map(modeName).join(" / "),
    versions.length === 1
      ? `Версия ${versions[0]}`
      : versions.length
        ? `Версии ${versions.join(", ")}`
        : "",
    unique("profile").join(", "),
    data.queued ? `В очереди: ${fmt(data.queued)}` : "",
  ]
    .filter(Boolean)
    .join("  ·  ");
  $("goal").textContent = data.goal
    .replaceAll("{case}", "[профиль–повтор]")
    .replaceAll("{session}", "[ID попытки]");
  $("goal").title = data.goal;
  $("model").textContent =
    `Агент: ${data.model}   /   Аналитик: ${data.analyst}`;
  if (!sessions.length) {
    $("headline").textContent = "Серия ещё не запущена";
    $("stats").hidden = true;
    document
      .querySelectorAll("#overview .spread, #overview .row, #profiles")
      .forEach((el) => (el.hidden = true));
    return;
  }
  metric(series.rate, "Успешные сессии");
  if (series.success) metric(fmt(effort(sessions)), "Действий на успех");
  else metric(fmt(sum(sessions, "actions")), "Всего действий");
  metric(known(series.total, series.incomplete), "Всего токенов");
  if (series.missing) metric(fmt(series.missing), "Вызовов без статистики");
  else if (series.noCalls) metric(fmt(series.noCalls), "Сессий без вызовов");
  else if (series.success) metric(fmt(series.per), "Токенов на успех");
  else metric(fmt(sum(sessions, "calls")), "Вызовы агентов");
  let headline = "Результаты проверки";
  if (modes.length === 2) {
    const a = modeStats("vision"),
      b = modeStats("compact");
    const balanced =
      modeRows("vision").length === modeRows("compact").length &&
      a.success === b.success;
    headline = `Успешные сессии: Vision ${a.rate}, Compact ${b.rate}`;
    if (balanced && a.per > 0 && b.per !== null && !data.queued) {
      const diff = 100 * (b.per / a.per - 1);
      headline =
        diff === 0
          ? "Vision и Compact потратили поровну токенов на успех"
          : `Compact: на ${fmt(Math.abs(diff))}% ${diff < 0 ? "меньше" : "больше"} токенов на успех, чем Vision`;
    }
    tokenChart(a, b);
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
      bar(variant(v), effort(rows(v)), Math.max(a, b), "", false, rows(v));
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
  $("headline").textContent =
    data.queued || sessions.some((r) => r.status === "running")
      ? `Серия не завершена: ${fmt(series.success)} успешных сессий`
      : headline;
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
        `${modeName(m)} · ${desc[d.decision]}. ` +
          (d.pairs
            ? `Пар: ${d.pairs}. Δ успехов: ${fmt(100 * d.delta)} п.п. · p = ${d.p.toLocaleString("ru-RU", { maximumSignificantDigits: 4 })}`
            : "Проверьте пары и технические ошибки."),
        d.code === 1 ? "bad" : "",
      );
    }
    if (note) insight(m, note);
  }
  if (versions.length > 1 && modes.length > 1) {
    // Аналитик работает сразу по режиму: его расход нельзя отнести к одной версии.
    const box = $("insights");
    const notes = [...box.children];
    box.replaceChildren();
    box.previousElementSibling.textContent = "Сравнение версий";
    const lines = [];
    for (const v of versions) {
      for (const m of modes) {
        const rows = modeRows(m).filter((r) => r.version === v);
        if (!rows.length) continue;
        const s = stats(rows);
        const requests = rows.reduce(
          (n, r) =>
            n +
            r.steps.filter((step) => step.action.action === "inspect").length,
          0,
        );
        lines.push([
          variant(v),
          modeName(m),
          s.rate,
          m === "compact" ? requests : "—",
          known(s.total, s.incomplete),
        ]);
      }
    }
    table(box, ["Версия", "Режим", "Успехи", "Запросы кадра", "Токены"], lines);
    make(
      box,
      "p",
      "Токены агентов без анализа. Запросы кадра — команды inspect в последних попытках Compact. Vision получает кадр на каждом шаге.",
      "muted",
    );
    if (notes.length) {
      make(box, "h2", "Наблюдения аналитика");
      box.append(...notes);
    }
  } else if (!$("insights").children.length) {
    $("insights").previousElementSibling.textContent = "Последняя сессия";
    const r = sessions.at(-1);
    const step = r.steps.at(-1);
    insight(r.mode, {
      session: r.id,
      step: step?.step,
      summary: `${r.profile} · ${label(r.status)}. Действий: ${r.actions}.`,
    });
    make($("insights"), "small", "Анализ не сохранён");
  }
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
        modeName(r.mode),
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
  if (!sessions.length) {
    make($("billing"), "p", "Нет запущенных сессий", "muted");
    return;
  }
  const row = (name, s) => [
    name,
    known(s.input, s.incomplete),
    known(s.output, s.incomplete),
    known(s.total, s.incomplete),
    s.rate,
    fmt(s.per),
    s.incomplete ? "Пропуск" : "Полные",
  ];
  table(
    $("billing"),
    ["Режим", "Вход", "Выход", "Всего", "Успехи", "На успех", "Данные"],
    [
      ...modes.map((m) => row(modeName(m), modeStats(m))),
      ...(modes.length > 1 ? [row("Серия", series)] : []),
    ],
  );
  make(
    $("billing"),
    "p",
    "В итог входят повторы и анализ. Расход на успех считаем только при полной статистике и хотя бы одной успешной сессии.",
    "muted",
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
        modeName(m) + " · " + role,
        sum(rows, "calls"),
        known(i, sum(rows, "missing")),
        known(o, sum(rows, "missing")),
        known(i + o, sum(rows, "missing")),
        sum(rows, "missing"),
      ]);
    }
  }
  table(
    $("billing"),
    ["Источник", "Вызовы", "Вход", "Выход", "Всего", "Без статистики"],
    parts,
  );
  make(
    $("billing"),
    "p",
    "Вызовы прошлых попыток учтены в исходной сессии.",
    "muted",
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
  if (!rows.length) {
    make(
      $("list"),
      "p",
      sessions.length
        ? "Нет сессий с такими параметрами"
        : "Нет запущенных сессий",
      "muted",
    );
    return;
  }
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
      modeName(r.mode),
      make(
        null,
        "span",
        label(r.status),
        r.status === "success" ? "ok" : "bad",
      ),
      r.actions,
      known(r.input, r.missing || !r.calls),
      known(r.output, r.missing || !r.calls),
      !r.calls ? "Без вызовов" : known(r.input + r.output, r.missing),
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
  if (!rows.length) {
    make($("graph"), "p", "Нет маршрутов для выбранных условий", "muted");
    return;
  }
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
    "Чем чаще встречался путь, тем толще линия. Выберите шаг или переход, чтобы открыть кадры.",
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
    "errors.jsonl": "Ошибки",
  };
  for (const f of r.files) {
    if (f.endsWith(".png")) frames.push([f, files[f], files[f]]);
    else link($("logs"), files[f], r.folder + "/" + f);
  }
  $("image").hidden = !frames.length;
  if (!frames.length) {
    $("image").removeAttribute("src");
    $("original").removeAttribute("href");
  }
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
  $("steps")
    .querySelector("[aria-current]")
    ?.scrollIntoView({ block: "nearest", inline: "nearest" });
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
  for (const val of unique(k))
    $(k).add(new Option(k === "mode" ? modeName(val) : val, val));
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
