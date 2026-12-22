"""Браузерная сессия, клиент модели и проверка результата по сценарию."""

import base64
import json
import time
import urllib.request as http
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError

ROOT = Path(__file__).resolve().parents[1]


def prompt_text(name, **values):
    template = (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    return template.rstrip("\n").format(**values)


# Адрес получателя API-ключа не зависит от URL тестируемого сайта.
PROXY = "https://llm-proxy.spirit.culab.ru"
# Система координат модели должна совпадать с viewport браузера.
DEFAULT_VIEWPORT = {"width": 960, "height": 720}
HISTORY_LENGTH = 4  # Последние действия нужны, чтобы модель не теряла контекст.
SETTLE_MS = 200  # Короткая пауза перед кадром, не гарантия загрузки данных.


def append(path, data):
    with path.open("a") as f:
        print(json.dumps(data, ensure_ascii=False), file=f)


def records(path):
    return (
        [json.loads(s) for s in path.read_text().splitlines()] if path.exists() else []
    )


class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class ModelError(Exception):
    pass


def ask(folder, model, prompt, schema, images=(), timeout=40, role="agent"):
    """Выполняет запрос со схемой ответа и записывает usage в журнал попытки."""
    cfg = dict(
        line.strip().split("=", 1)
        for line in (ROOT / ".env").read_text().splitlines()
        if "=" in line
    )
    if cfg["LLM_BASE_URL"].strip().strip("\"'").rstrip("/") != PROXY:
        raise ValueError("Unexpected proxy URL")
    key = cfg["LLM_API_KEY"].strip().strip("\"'")
    content = [{"type": "text", "text": prompt}]
    for image in images:
        url = "data:image/png;base64," + base64.b64encode(image.read_bytes()).decode()
        content.append({"type": "image_url", "image_url": {"url": url}})
    obj = {
        "type": "object",
        "properties": schema,
        "required": list(schema),
        "additionalProperties": False,
    }
    body = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": role, "strict": True, "schema": obj},
        },
    }
    req = http.Request(
        PROXY + "/chat/completions",
        json.dumps(body).encode(),
        {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    deadline = time.monotonic() + timeout
    for attempt in range(1, 4):
        item = {
            "role": role,
            "model": model,
            "images": [i.name for i in images],
            "usage": None,
            "attempt": attempt,
        }
        try:
            return _request(
                folder, req, schema, item, max(0.001, deadline - time.monotonic())
            )
        except ModelError as exc:
            # Повторяется запрос к модели, а не действие в браузере.
            delay = 2 ** (attempt - 1)
            if (
                str(exc) not in {"502", "503", "504"}
                or attempt == 3
                or time.monotonic() + delay >= deadline
            ):
                raise
            print(f"API: {exc}, повтор {attempt}/2 через {delay} с", flush=True)
            time.sleep(delay)
            if time.monotonic() >= deadline:
                raise


def _request(folder, req, schema, item, timeout):
    start = time.monotonic()
    try:
        with http.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            data = json.load(response)
        item.update(usage=data.get("usage"), request=data.get("id"))
        result = json.loads(data["choices"][0]["message"]["content"])
        if not isinstance(result, dict) or set(result) != set(schema):
            raise ValueError("Invalid response")
        return result
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
    ) as exc:
        if isinstance(exc, HTTPError):
            exc.close()
        item["error"] = str(getattr(exc, "code", type(exc).__name__))
        raise ModelError(item["error"]) from None
    finally:
        # Учитываем и сбой: неизвестная стоимость не равна нулевому расходу.
        item["seconds"] = round(time.monotonic() - start, 2)
        append(folder / "calls.jsonl", item)


def usage(calls):
    pairs = [
        (u.get("prompt_tokens"), u.get("completion_tokens"))
        for c in calls
        if (u := c.get("usage"))
    ]
    valid = [(a, b) for a, b in pairs if isinstance(a, int) and isinstance(b, int)]
    return sum(a for a, b in valid), sum(b for a, b in valid), len(calls) - len(valid)


def site_url(cfg, version):
    """Только версия A может использовать адрес по умолчанию."""
    url = cfg.get("urls", {}).get(version, cfg.get("url") if version == "A" else None)
    if url is None:
        raise ValueError(
            f"Нет адреса версии {version}: укажите url для A или urls.{version}"
        )
    if not isinstance(url, str):
        raise TypeError("Адрес сайта должен быть строкой")
    base = urlsplit(url)
    if (
        base.scheme not in ("http", "https")
        or not base.hostname
        or base.username is not None
    ):
        raise ValueError(f"Для версии {version} нужен HTTP(S) URL без учётных данных")
    return url


def prepare(browser, cfg, version):
    """Изолируем cookies и localStorage. Серверную БД контекст не изолирует."""
    url = site_url(cfg, version)
    base = urlsplit(url)
    ctx = browser.new_context(
        viewport=cfg.get("viewport", DEFAULT_VIEWPORT),
        service_workers="block",
        accept_downloads=False,
    )
    ctx.set_default_timeout(4000)

    def guard(route):
        # Сравниваем протокол, хост и порт каждого запроса со стартовой страницей.
        dest = urlsplit(route.request.url)
        if (dest.scheme, dest.netloc) != (base.scheme, base.netloc):
            return route.abort()
        # Не следуем за перенаправлением: оно может вести на посторонний сайт.
        try:
            res = route.fetch(max_redirects=0, timeout=5000)
            if 300 <= res.status < 400:
                return route.abort()
            route.fulfill(response=res)
        except BrowserError:
            route.abort()

    ctx.route("**/*", guard)
    ctx.route_web_socket("**/*", lambda ws: ws.close())
    page = ctx.new_page()
    ctx.on("page", lambda popup: popup.close())
    page.goto(url, wait_until="domcontentloaded", timeout=10000)
    if cfg.get("start_ready"):
        page.locator(cfg["start_ready"]).first.wait_for(state="visible")
    return page


def verify(page, check):
    """Проверяем сохранённое состояние после reload, независимо от ответа done."""
    page.reload(wait_until="domcontentloaded")
    if check.get("click"):
        page.locator(check["click"]).click()
    if check.get("ready"):
        page.locator(check["ready"]).first.wait_for(state="visible")
    rows = page.locator(check["selector"]).all()

    def matches(row):
        if not row.is_visible():
            return False
        # Текст и атрибуты должны совпасть в одной записи, не в соседних.
        text = row.inner_text()
        if check.get("separator"):
            text = text.replace(check["separator"], "\n")
        lines = [line.strip() for line in text.splitlines()]
        if not all(t in lines for t in check["exact"]):
            return False
        for rule in check.get("attributes", []):
            field = row.locator(rule["selector"])
            if (
                field.count() != 1
                or field.get_attribute(rule["name"]) != rule["equals"]
            ):
                return False
        return True

    return (check.get("allow_other_rows", False) or len(rows) == 1) and sum(
        matches(row) for row in rows
    ) == 1


# Номер элемента — индекс в снимке текущего экрана, не постоянный DOM id.
# Проверка elementFromPoint исключает контролы вне экрана и под перекрытием.
SNAPSHOT = """() => {
 const controls=[];
 for(const el of document.querySelectorAll('button,a,input,select,textarea,[role=button]')){
   const r=el.getBoundingClientRect(), x=Math.round(r.x+r.width/2),y=Math.round(r.y+r.height/2);
   if(!el.contains(document.elementFromPoint(x,y))||el.disabled) continue;
   if(el.type==='password'||el.type==='file') continue;
   const caption=el.labels?.[0]?.innerText?.split('\\n')[0];
   const label=el.tagName==='SELECT'?(caption||'select'):(el.innerText||el.placeholder||caption||el.type||el.tagName);
   let state=['checkbox','radio'].includes(el.type)?(el.checked?'checked':'unchecked'):['INPUT','TEXTAREA'].includes(el.tagName)?el.value:'';
   if(el.type==='date')state='date '+state;
   if(el.tagName==='SELECT')state='select: '+el.selectedOptions[0]?.label+'; '+[...el.options].filter(o=>!o.disabled&&!o.hidden).slice(0,25).map(o=>o.label).join(' / ').slice(0,400);
   controls.push({x,y,label:label.slice(0,70),state});
 }
 return controls;
}"""


def observe(page, controls):
    """Для compact вместо HTML передаём текст экрана и пронумерованные элементы."""
    text = page.evaluate("""() => {
      let out=[]; const w=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
      while(w.nextNode()){const n=w.currentNode;if(!n.textContent.trim())continue;
        let r=document.createRange();r.selectNodeContents(n);let b=r.getBoundingClientRect();
        if(b.width && b.bottom>0 && b.top<innerHeight && b.left<innerWidth && b.right>0 &&
          getComputedStyle(n.parentElement).visibility==='visible')out.push(n.textContent.trim());}
      return out.join(' | ').slice(0,1800);
    }""")
    return (
        text
        + "\n"
        + " ".join(f"[{i}] {c['label']} {c['state']}" for i, c in enumerate(controls))
    )


def decide(folder, cfg, profile, history, screen, view, seconds):
    # У vision цель действия — координаты. У compact — номер элемента.
    visual = view is None
    actions = ["click", "type", "scroll", "done", "give_up"] + (
        [] if visual else ["inspect"]
    )
    if cfg.get("forms"):
        actions.extend(["key", "choose"])
    schema = {
        "action": {"type": "string", "enum": actions},
        "value": {"type": "string"},
    }
    for field in ["x", "y"] if visual else ["id"]:
        schema[field] = {"type": "integer"}
    guide = (
        prompt_text("vision", **cfg.get("viewport", DEFAULT_VIEWPORT))
        if visual
        else prompt_text("compact", view=view)
    )
    if cfg.get("forms"):
        guide = prompt_text("forms") + "\n" + guide
    prompt = prompt_text(
        "user",
        profile=cfg["profiles"][profile],
        goal=cfg["goal"],
        history=json.dumps(history[-HISTORY_LENGTH:], ensure_ascii=False),
        guide=guide,
    )
    return ask(
        folder,
        cfg["model"],
        prompt,
        schema,
        [screen] if visual else [],
        timeout=min(seconds, 40),
    )


def execute(page, a, controls):
    """Исполняем одну команду Playwright и возвращаем подпись для журнала."""
    kind = a["action"]
    if kind == "scroll":
        page.mouse.wheel(0, -420 if a["value"] == "up" else 420)
        return "↑" if a["value"] == "up" else "↓"
    if kind == "key":
        if a["value"] not in {"Enter", "Escape", "Tab", "ArrowDown", "ArrowUp"}:
            return "invalid key"
        page.keyboard.press(a["value"])
        return a["value"]
    if kind not in ("click", "type", "choose"):
        return kind
    if "id" in a:
        if not 0 <= a["id"] < len(controls):
            return "invalid id"
        target = controls[a["id"]]
        # После обновления DOM старый индекс может указывать на другой элемент.
        current = page.evaluate(SNAPSHOT)
        if a["id"] >= len(current) or current[a["id"]] != target:
            return "stale id"
        x, y = target["x"], target["y"]
    else:
        x, y = a["x"], a["y"]
    viewport = page.viewport_size
    if not (0 <= x < viewport["width"] and 0 <= y < viewport["height"]):
        return "outside"
    label = page.evaluate(
        """([x,y])=>{let e=document.elementFromPoint(x,y)?.closest('button,a,input,select,textarea,[role=button]');return (e?.innerText||e?.placeholder||e?.type||'промах').slice(0,70)}""",
        [x, y],
    )
    if kind in ("type", "choose"):
        el = page.evaluate_handle(
            "([x,y])=>document.elementFromPoint(x,y)", [x, y]
        ).as_element()
        if not el:
            return "промах"
        try:
            field = el.evaluate('e=>e.tagName === "SELECT" ? "select" : e.type')
            if kind == "choose":
                if field != "select" or not el.evaluate(
                    "(e,text)=>[...e.options].some(o=>o.label===text&&!o.disabled&&!o.hidden)",
                    a["value"],
                ):
                    return "invalid option"
                el.select_option(label=a["value"], timeout=1500)
                return "Выбор: " + a["value"]
            if field in ("password", "file", "select"):
                return "unsupported field"
            if field in ("date", "datetime-local", "time", "month", "week"):
                try:
                    el.fill(a["value"], timeout=1500)
                except BrowserError:
                    return "invalid date or time"
                return label
            # На обычном div или body is_editable() выбрасывает исключение.
            if (
                not el.evaluate(
                    'e => e.isContentEditable || e.matches("input,textarea")'
                )
                or not el.is_editable()
            ):
                return "промах"
        finally:
            el.dispose()
    page.mouse.click(x, y)
    if kind == "type":
        page.keyboard.press("ControlOrMeta+a")
        page.keyboard.insert_text(a["value"])
    return label


def session(browser, folder, cfg, job, policy=decide):
    deadline = time.monotonic() + cfg["seconds"]
    # {case} одинаков для сравниваемых режимов и версий, {session} уникален для попытки.
    case = f"{list(cfg['profiles']).index(job['profile']) + 1}-{job['rep'] + 1}"
    cfg = json.loads(
        json.dumps(cfg).replace("{case}", case).replace("{session}", folder.name)
    )
    page = prepare(browser, cfg, job["version"])
    history = []
    inspect = False
    reason = "step_limit"
    for n in range(1, cfg["steps"] + 1):
        # Кадр до действия сохраняем и в compact: он нужен для разбора, не для запроса.
        page.wait_for_timeout(SETTLE_MS)
        screen = folder / f"{n}.png"
        page.screenshot(path=screen)
        # inspect даёт агенту одно визуальное наблюдение, не меняя режим всей серии.
        visual = job["mode"] == "vision" or inspect
        controls = [] if visual else page.evaluate(SNAPSHOT)
        view = None if visual else observe(page, controls)
        if sum(usage(records(folder / "calls.jsonl"))[:2]) >= cfg["tokens"]:
            reason = "token_limit"
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reason = "time_limit"
            break
        a = policy(folder, cfg, job["profile"], history, screen, view, remaining)
        # Сбой шлюза не отменяет следующий корректный ответ. Для отчёта
        # пропуски usage сохраняются, поэтому цена успеха останется неизвестной.
        calls = records(folder / "calls.jsonl")
        inp, out, _ = usage(calls)
        missing = usage(calls[-1:])[2]
        if missing or inp + out > cfg["tokens"] or time.monotonic() > deadline:
            reason = (
                "usage_missing"
                if missing
                else "token_limit"
                if inp + out > cfg["tokens"]
                else "time_limit"
            )
            break
        try:
            label = execute(page, a, controls)
        except BrowserError as exc:
            append(
                folder / "steps.jsonl",
                {
                    "step": n,
                    "screen": screen.name,
                    "action": a,
                    "label": "browser_error",
                    "view": view,
                    "error": str(exc).splitlines()[0][:400],
                },
            )
            raise
        inspect = a["action"] == "inspect"
        history.append(a)
        append(
            folder / "steps.jsonl",
            {
                "step": n,
                "screen": screen.name,
                "action": a,
                "label": label,
                "view": view,
            },
        )
        if a["action"] in ("give_up", "done"):
            reason = a["action"]
            break
    # Проверяем результат даже на лимите шагов: последний клик мог уже сохранить данные.
    page.wait_for_timeout(SETTLE_MS)
    page.screenshot(path=folder / "last.png")
    try:
        passed = verify(page, cfg["verify"])
        page.screenshot(path=folder / "check.png")
    except BrowserError as exc:
        append(
            folder / "errors.jsonl",
            {"stage": "verify", "error": str(exc).splitlines()[0][:400]},
        )
        return "check_error"
    return "success" if passed else "failed" if reason == "done" else reason
