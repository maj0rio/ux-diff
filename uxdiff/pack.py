"""Сборка ZIP с исходным кодом и явно выбранными отчётами."""

import argparse
import json
import re
import sqlite3
from html import escape
from zipfile import ZIP_DEFLATED, ZipFile

from .engine import ROOT

SOURCE = ("README.md", "ux.py", "requirements.txt", ".gitignore", ".env.example")
FOLDERS = ("docs", "prompts", "scenarios", "sites", "tests", "ui", "uxdiff")
EVIDENCE = re.compile(
    r"(config\.json|index\.html|queue\.sqlite|compare\.json|(?:vision|compact)/(?:analysis\.json|calls\.jsonl)|\d+/[a-f0-9]+/(?:(?:\d+|check|last)\.png|(?:steps|calls|errors)\.jsonl))"
)


def files(series):
    for name in SOURCE:
        yield ROOT / name
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in {
                ".py",
                ".html",
                ".js",
                ".css",
                ".md",
                ".json",
            } and not path.name.startswith("."):
                yield path
    # Только указанные серии: остальные каталоги могут содержать данные других проектов.
    for name in series:
        folder = ROOT / "runs" / name
        for path in sorted(folder.rglob("*")):
            if EVIDENCE.fullmatch(path.relative_to(folder).as_posix()):
                yield path


def catalog(series):
    cards = []
    for name in series:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
            raise ValueError(f"Некорректное имя серии: {name}")
        folder = ROOT / "runs" / name
        for filename in ("config.json", "queue.sqlite", "index.html"):
            path = folder / filename
            if path.resolve() != path or not path.is_file():
                raise ValueError(f"Нет локального файла отчёта: {path}")
        cfg = json.loads((folder / "config.json").read_text())
        db = sqlite3.connect((folder / "queue.sqlite").as_uri() + "?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT mode,status FROM jobs").fetchall()
        finally:
            db.close()
        modes = " + ".join(sorted({mode for mode, _ in rows}))
        starts = sum(status != "queued" for _, status in rows)
        wins = sum(status == "success" for _, status in rows)
        url = f"runs/{name}/index.html"
        cards.append(f'''<article>
          <div><h2><a href="{url}">{name} →</a></h2><span class="mono">{escape(modes)}</span></div>
          <div><p>{escape(cfg["goal"])}</p>
          <a href="{url}#paths">Маршруты</a><a href="{url}#sessions">Сессии</a><a href="{url}#cost">Токены</a></div>
          <div class="result"><strong>{wins} / {starts}</strong><br>успехи / старты</div>
        </article>''')
    return (
        (ROOT / "ui/catalog.html").read_text().replace("{{reports}}", "\n".join(cards))
    )


def build(series):
    index = catalog(series) if series else None
    destination = ROOT / "dist" / ("UX-Diff.zip" if series else "UX-Diff-source.zip")
    destination.parent.mkdir(exist_ok=True)
    temp = destination.with_suffix(".tmp")
    with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
        for path in files(series):
            if path.resolve() != path or not path.is_file():
                raise ValueError(path)
            if path.suffix != ".png" and re.search(
                rb"eyJ[\w-]{15,}\.[\w-]+\.|Bearer\s+[\w-]{20,}", path.read_bytes()
            ):
                raise ValueError(f"Возможный секрет в {path.name}")
            archive.write(path, "UX-Diff/" + path.relative_to(ROOT).as_posix())
        if index:
            archive.writestr("UX-Diff/START.html", index)
    temp.replace(destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runs",
        nargs="+",
        default=[],
        metavar="NAME",
        help="Серии для экспорта. По умолчанию архив содержит только исходники.",
    )
    args = parser.parse_args()
    try:
        print(build(list(dict.fromkeys(args.runs))))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
