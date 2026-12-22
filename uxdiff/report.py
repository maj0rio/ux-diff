"""Анализ и отчёт. Только analyze вызывает модель, compare и render работают локально."""

import json
from collections import defaultdict
from math import comb

from .engine import ROOT, ask, prompt_text, records, usage

OUTCOMES = {"success", "failed", "give_up", "step_limit", "time_limit", "token_limit"}


def compare(jobs, mode):
    """Сравниваем A и B в одном режиме: пара = профиль и номер повтора."""
    # Если пара неполная или есть технический сбой, не объявляем UX-регрессию.
    pairs = defaultdict(dict)
    result = {"code": 2, "decision": "inconclusive", "mode": mode}
    for j in jobs:
        if j["mode"] != mode or j["version"] not in ("A", "B"):
            continue
        pair = pairs[j["profile"], j["rep"]]
        if j["status"] not in OUTCOMES or j["version"] in pair:
            return result
        pair[j["version"]] = j["status"] == "success"
    if not pairs or any(len(p) != 2 for p in pairs.values()):
        return result
    losses = sum(p["A"] and not p["B"] for p in pairs.values())
    gains = sum(p["B"] and not p["A"] for p in pairs.values())
    # В точном тесте Мак-Немара важны только пары с разными результатами.
    # Чем больше потерь в B относительно выигрышей, тем меньше вероятность p.
    n = losses + gains
    prob = sum(comb(n, k) for k in range(gains + 1)) / 2**n
    delta = (gains - losses) / len(pairs)
    result.update(pairs=len(pairs), losses=losses, gains=gains, p=prob, delta=delta)
    # Наши пороги для CI: 50 пар, падение не меньше 10 п.п. и p < 0,05.
    if len(pairs) >= 50:
        regression = delta <= -0.10 and prob < 0.05
        result.update(
            code=int(regression), decision="regression" if regression else "no_signal"
        )
    return result


def steps(root, job):
    return records(root / job["folder"] / "steps.jsonl") if job["folder"] else []


def analyze(root, cfg, jobs):
    """Отдельно для каждого режима просим модель найти шаг, но не выставлять успех."""
    if any(j["status"] in ("queued", "running") for j in jobs):
        raise ValueError(
            "Сначала завершите серию. Для промежуточного отчёта используйте report."
        )
    for mode in sorted({j["mode"] for j in jobs}):
        dest = root / mode
        dest.mkdir(exist_ok=True)
        subset = [j for j in jobs if j["mode"] == mode and j["status"] in OUTCOMES]
        logs = {
            str(j["id"]): [
                j["profile"],
                j["status"],
                [
                    [s["step"], s["action"]["action"], s["label"]]
                    for s in steps(root, j)
                ],
            ]
            for j in subset
        }
        if not any(row[2] for row in logs.values()):
            continue
        prompt = prompt_text(
            "analyst", goal=cfg["goal"], logs=json.dumps(logs, ensure_ascii=False)
        )
        data = ask(
            dest,
            cfg["analyst"],
            prompt,
            {
                "session": {"type": "integer"},
                "step": {"type": "integer"},
                "summary": {"type": "string"},
            },
            role="analyst",
        )
        # Проверяем ссылку на шаг. Правдоподобие объяснения сверяем с самим кадром.
        if not any(
            s[0] == data["step"]
            for s in logs.get(str(data["session"]), [None, None, []])[2]
        ):
            raise ValueError("Аналитик сослался на отсутствующий шаг")
        (dest / "analysis.json").write_text(json.dumps(data, ensure_ascii=False))


def cost(calls):
    inp, out, missing = usage(calls)
    return {"input": inp, "output": out, "missing": missing, "calls": len(calls)}


def evidence(root, job):
    # Расход берём по всем попыткам, а исход и маршрут — по последней.
    calls = [
        c for log in (root / str(job["id"])).glob("*/calls.jsonl") for c in records(log)
    ]
    folder = job["folder"]
    files = ["last.png", "check.png", "steps.jsonl", "calls.jsonl"]
    links = [f for f in files if folder and (root / folder / f).exists()]
    trace = [
        {k: s[k] for k in ("step", "label", "action", "screen")}
        for s in steps(root, job)
    ]
    count = sum(
        s["action"]["action"] in ("click", "type", "scroll", "choose", "key")
        for s in trace
    )
    return {**job, "steps": trace, "actions": count, "files": links, **cost(calls)}


def dataset(root, cfg, jobs):
    sessions = [evidence(root, j) for j in jobs if j["status"] != "queued"]
    modes = {}
    for mode in sorted({j["mode"] for j in jobs}):
        dest = root / mode
        analysis = dest / "analysis.json"
        modes[mode] = {
            "cost": cost(records(dest / "calls.jsonl")),
            "decision": compare(jobs, mode),
            "note": json.loads(analysis.read_text()) if analysis.exists() else None,
        }
    # Названия версий принадлежат сценарию. По адресу сайта их не угадываем.
    variants = cfg.get("variants", {})
    return {
        "name": root.name,
        "goal": cfg["goal"],
        "model": cfg["model"],
        "analyst": cfg["analyst"],
        "variants": variants,
        "modes": modes,
        "sessions": sessions,
        "queued": len(jobs) - len(sessions),
    }


def render(root, cfg, jobs):
    ui = ROOT / "ui"
    html = (ui / "report.html").read_text()
    for filename in ["report.css", "report.js"]:
        html = html.replace("{{" + filename + "}}", (ui / filename).read_text())
    # Текст сайта может содержать </script>. Вставляем данные как JSON, а не HTML.
    raw = json.dumps(dataset(root, cfg, jobs), ensure_ascii=False).replace(
        "<", r"\u003c"
    )
    out = root / "index.html"
    tmp = root / "index.html.tmp"
    tmp.write_text(html.replace("{{data}}", raw), encoding="utf-8")
    tmp.replace(out)
    print(out)
