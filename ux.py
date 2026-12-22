"""CLI и управление очередью браузерных сессий."""

import argparse
import fcntl
import json
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

from uxdiff.engine import ROOT, BrowserError, ModelError, append, session, site_url

RETRYABLE_STATUSES = ("browser_error", "api_error", "check_error", "usage_missing")


def connect(root):
    db = sqlite3.connect(root / "queue.sqlite", isolation_level=None, timeout=20)
    db.row_factory = sqlite3.Row
    return db


def plan(root, cfg, versions, modes, repeats):
    """Сохраняет конфигурацию и создаёт задания для всех комбинаций параметров."""
    # Проверяем параметры до создания папки: при ошибке имя серии останется свободным.
    for version in versions:
        site_url(cfg, version)
    if "viewport" in cfg:
        size = cfg["viewport"]
        if (
            not isinstance(size, dict)
            or set(size) != {"width", "height"}
            or any(type(v) is not int or v <= 0 for v in size.values())
        ):
            raise ValueError("viewport: нужны положительные целые width и height")
    if (
        not cfg.get("profiles")
        or not cfg["verify"]["exact"]
        or min(cfg[k] for k in ("tokens", "seconds", "steps")) <= 0
    ):
        raise ValueError("Нужны профили, непустая проверка и положительные лимиты")
    if len(set(versions)) != len(versions) or len(set(modes)) != len(modes):
        raise ValueError("Повторяющийся режим или версия")
    root.mkdir(parents=True, exist_ok=False)
    (root / "config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2))
    db = connect(root)
    db.execute(
        'CREATE TABLE jobs(id INTEGER PRIMARY KEY, version, mode, profile, rep, status DEFAULT "queued", folder, UNIQUE(version,mode,profile,rep))'
    )
    db.execute("BEGIN")
    for i in range(repeats):
        for p, profile in enumerate(cfg["profiles"]):
            # Чередуем порядок, чтобы один режим не запускался первым во всех парах.
            order = 1 if (i + p) % 2 == 0 else -1
            for version in versions[::order]:
                for mode in modes[::order]:
                    db.execute(
                        "INSERT INTO jobs(version,mode,profile,rep) VALUES(?,?,?,?)",
                        (version, mode, profile, i),
                    )
    db.commit()
    print("В очереди:", db.execute("SELECT count(*) FROM jobs").fetchone()[0])
    db.close()


def worker(root, cfg):
    """Исполняет задания в отдельном экземпляре Chromium с собственным подключением SQLite."""
    db = connect(root)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        while True:
            # Один SQL-запрос одновременно выбирает и помечает задание. Два потока
            # не смогут забрать одну и ту же сессию.
            job = db.execute(
                "UPDATE jobs SET status='running' WHERE id=(SELECT min(id) FROM jobs WHERE status='queued') RETURNING *"
            ).fetchone()
            if not job:
                break
            # Повтор после сбоя получает новую папку. Стоимость прошлой попытки сохраняется.
            folder = root / str(job["id"]) / uuid.uuid4().hex[:10]
            folder.mkdir(parents=True)
            db.execute(
                "UPDATE jobs SET folder=? WHERE id=?",
                (str(folder.relative_to(root)), job["id"]),
            )
            try:
                if not browser.is_connected():
                    browser = pw.chromium.launch()
                status = session(browser, folder, cfg, job)
            except ModelError as e:
                print("API:", e)
                status = "api_error"
            except BrowserError as exc:
                status = "browser_error"
                message = (
                    str(exc).splitlines()[0][:400] if str(exc) else type(exc).__name__
                )
                append(folder / "errors.jsonl", {"stage": "browser", "error": message})
                print(f"Сессия {job['id']}: {message}", flush=True)
            finally:
                for context in browser.contexts:
                    context.close()
            db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job["id"]))
            print(
                job["id"],
                job["version"],
                job["mode"],
                job["profile"],
                status,
                flush=True,
            )
            if status in ("api_error", "usage_missing"):
                break
        browser.close()
    db.close()


def run(root, args):
    cfg = json.loads((root / "config.json").read_text())
    from uxdiff.report import analyze, compare, render

    if args.command == "reset":
        archive = root.parent / "archive"
        archive.mkdir(exist_ok=True)
        target = archive / (root.name + "-" + uuid.uuid4().hex[:8])
        root.rename(target)
        print("Серия перенесена в", target)
        return 0

    if args.command == "run":
        db = connect(root)
        # Серия уже заблокирована в main: running остались от прерванного запуска.
        db.execute("UPDATE jobs SET status='queued' WHERE status='running'")
        if getattr(args, "retry_errors", False):
            # Повтор технических ошибок только по явной команде: сайт мог сохранить данные.
            db.executemany(
                "UPDATE jobs SET status='queued' WHERE status=?",
                [(s,) for s in RETRYABLE_STATUSES],
            )
        db.close()
        with ThreadPoolExecutor(args.workers) as pool:
            futures = [pool.submit(worker, root, cfg) for _ in range(args.workers)]
            for f in futures:
                f.result()
    db = connect(root)
    jobs = [dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY id")]
    db.close()
    if args.command == "analyze":
        analyze(root, cfg, jobs)
    render(root, cfg, jobs)
    if args.command == "run":
        queued = sum(j["status"] == "queued" for j in jobs)
        errors = sum(j["status"] in RETRYABLE_STATUSES for j in jobs)
        if queued or errors:
            print(
                f"Осталось в очереди: {queued}. Технические ошибки: {errors}. Повтор: run {root.name} --retry-errors"
            )
            return 1
    if args.command == "compare":
        result = compare(jobs, args.compare_mode)
        print(json.dumps(result, ensure_ascii=False))
        (root / "compare.json").write_text(json.dumps(result, indent=2))
        return result["code"]


def main():
    cli = argparse.ArgumentParser(
        description="UX Diff · plan создаёт очередь, run запускает браузеры, analyze вызывает аналитика, report и compare работают офлайн, reset переносит серию в архив."
    )
    cli.add_argument(
        "command", choices=["plan", "run", "report", "analyze", "compare", "reset"]
    )
    cli.add_argument("name")
    cli.add_argument("--config", type=Path, help="JSON-сценарий. Обязателен для plan.")
    cli.add_argument(
        "--versions",
        nargs="+",
        default=["A"],
        help="Ключи из urls. По умолчанию A (поле url).",
    )
    cli.add_argument(
        "--modes",
        nargs="+",
        choices=["vision", "compact"],
        default=["vision", "compact"],
    )
    cli.add_argument("--repeats", type=int, default=1)
    cli.add_argument("--workers", type=int, default=1)
    cli.add_argument("--compare-mode", default="compact", choices=["vision", "compact"])
    cli.add_argument(
        "--retry-errors",
        action="store_true",
        help="run: вернуть в очередь технически неудачные попытки. Может повторить запись на сайте.",
    )
    args = cli.parse_args()
    if args.retry_errors and args.command != "run":
        cli.error("--retry-errors доступен только для run")
    if (
        not re.fullmatch("[a-zA-Z0-9_-]+", args.name)
        or min(args.workers, args.repeats) < 1
    ):
        cli.error("Некорректные параметры")
    root = ROOT / "runs" / args.name
    if args.name == "archive":
        cli.error("archive — служебный каталог")
    if args.command == "plan":
        if root.exists():
            cli.error("Серия уже существует. Выберите новое имя или выполните reset.")
        if args.config is None or not args.config.is_file():
            cli.error("Для plan укажите --config <путь к JSON-сценарию>")
        try:
            plan(
                root,
                json.loads(args.config.read_text()),
                args.versions,
                args.modes,
                args.repeats,
            )
        except (ValueError, KeyError, TypeError) as exc:
            cli.error(f"Проверьте сценарий: {exc}")
    else:
        if not (root / "queue.sqlite").is_file():
            cli.error("Нет серии. Сначала выполните plan.")
        # Два процесса не должны одновременно менять очередь одной серии.
        with (root / "lock").open("w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                cli.error("Серия уже занята другим процессом")
            return run(root, args)


if __name__ == "__main__":
    raise SystemExit(main())
