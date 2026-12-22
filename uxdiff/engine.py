import base64
import json
import time
import urllib.request as http
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error as BrowserError

ROOT = Path(__file__).resolve().parents[1]


def prompt_text(name, **values):
    template = (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")
    return template.rstrip("\n").format(**values)


PROXY = "https://llm-proxy.spirit.culab.ru"
DEMO = "https://afisha.test/"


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
    item = {
        "role": role,
        "model": model,
        "images": [i.name for i in images],
        "usage": None,
    }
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
        item["error"] = str(getattr(exc, "code", type(exc).__name__))
        raise ModelError(item["error"]) from None
    finally:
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


def prepare(browser, cfg, version):
    ctx = browser.new_context(
        viewport={"width": 960, "height": 720},
        service_workers="block",
        accept_downloads=False,
    )
    ctx.set_default_timeout(4000)
    url = cfg.get("urls", {}).get(version, cfg["url"])
    base = urlsplit(url)
    if base.scheme not in ("http", "https") or base.username:
        raise ValueError("Invalid site URL")

    def guard(route):
        dest = urlsplit(route.request.url)
        if (dest.scheme, dest.netloc) != (base.scheme, base.netloc):
            return route.abort()
        if url == DEMO:
            html = (
                (ROOT / "sites" / "afisha.html")
                .read_text()
                .replace(
                    "__LABEL__",
                    ""
                    if version == "B" and cfg.get("experiment", "filter") == "filter"
                    else "Фильтры",
                )
                .replace(
                    "__CONFIRM__",
                    str(version == "B" and cfg.get("experiment") == "confirm").lower(),
                )
            )
            return route.fulfill(
                content_type="text/html; charset=utf-8",
                body=html.replace("__BROKEN__", str(version == "broken").lower()),
            )
        # Do not let the browser automatically follow an unchecked redirect.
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
    page.reload(wait_until="domcontentloaded")
    if check.get("click"):
        page.locator(check["click"]).click()
    if check.get("ready"):
        page.locator(check["ready"]).first.wait_for(state="visible")
    rows = page.locator(check["selector"]).all()

    def matches(row):
        if not row.is_visible():
            return False
        lines = [
            line.strip() for line in row.inner_text().replace(" · ", "\n").splitlines()
        ]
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


# IDs only address visible controls. No hidden labels or selectors in the observation.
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
    guide = prompt_text("vision") if visual else prompt_text("compact", view=view)
    if cfg.get("forms"):
        guide = prompt_text("forms") + "\n" + guide
    prompt = prompt_text(
        "user",
        profile=cfg["profiles"][profile],
        goal=cfg["goal"],
        history=json.dumps(history[-4:], ensure_ascii=False),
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
        current = page.evaluate(SNAPSHOT)
        if a["id"] >= len(current) or current[a["id"]] != target:
            return "stale id"
        x, y = target["x"], target["y"]
    else:
        x, y = a["x"], a["y"]
    if not (0 <= x < 960 and 0 <= y < 720):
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
            if not el.is_editable():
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
    # Keep test inputs identical across the two modes and versions of a pair.
    case = f"{list(cfg['profiles']).index(job['profile']) + 1}-{job['rep'] + 1}"
    cfg = json.loads(
        json.dumps(cfg).replace("{case}", case).replace("{session}", folder.name)
    )
    page = prepare(browser, cfg, job["version"])
    history = []
    inspect = False
    reason = "step_limit"
    for n in range(1, cfg["steps"] + 1):
        page.wait_for_timeout(200)
        screen = folder / f"{n}.png"
        page.screenshot(path=screen)
        controls = page.evaluate(SNAPSHOT)
        view = None if job["mode"] == "vision" or inspect else observe(page, controls)
        if sum(usage(records(folder / "calls.jsonl"))[:2]) >= cfg["tokens"]:
            reason = "token_limit"
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reason = "time_limit"
            break
        a = policy(folder, cfg, job["profile"], history, screen, view, remaining)
        inp, out, missing = usage(records(folder / "calls.jsonl"))
        if missing or inp + out > cfg["tokens"] or time.monotonic() > deadline:
            reason = (
                "usage_missing"
                if missing
                else "token_limit"
                if inp + out > cfg["tokens"]
                else "time_limit"
            )
            break
        label = execute(page, a, controls)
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
    page.wait_for_timeout(200)
    page.screenshot(path=folder / "last.png")
    try:
        passed = verify(page, cfg["verify"])
        page.screenshot(path=folder / "check.png")
    except BrowserError:
        return "check_error"
    return "success" if passed else "failed" if reason == "done" else reason
