"""Сборка комплекта для сдачи. Не участвует в управлении браузером."""

import re
from zipfile import ZIP_DEFLATED, ZipFile

from .engine import ROOT

# Явный список серий защищает от случайного включения чужих данных в архив.
DEMOS = (
    "benchmark",
    "board",
    "hundred",
    "demo",
    "pilot",
    "confirm",
    "save",
    "tracker-demo",
    "thousand",
)
SOURCE = (
    "README.md",
    "START.html",
    "ux.py",
    "requirements.txt",
    ".gitignore",
    ".env.example",
)
FOLDERS = ("docs", "prompts", "scenarios", "sites", "tests", "ui", "uxdiff")
EVIDENCE = re.compile(
    r"(config\.json|index\.html|queue\.sqlite|compare\.json|(?:vision|compact)/(?:analysis\.json|calls\.jsonl)|\d+/[a-f0-9]+/(?:(?:\d+|check|last)\.png|(?:steps|calls)\.jsonl))"
)


def files():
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
    for demo in DEMOS:
        folder = ROOT / "runs" / demo
        if not (folder / "queue.sqlite").exists() or (
            demo != "thousand" and not (folder / "index.html").exists()
        ):
            raise FileNotFoundError(f"Нет сохранённой серии {demo}")
        for path in sorted(folder.rglob("*")):
            if EVIDENCE.fullmatch(path.relative_to(folder).as_posix()):
                yield path


def main():
    destination = ROOT / "dist" / "UX-Diff.zip"
    destination.parent.mkdir(exist_ok=True)
    temp = destination.with_suffix(".tmp")
    with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
        for path in files():
            if path.resolve() != path or not path.is_file():
                raise ValueError(path)
            if path.suffix != ".png" and re.search(
                rb"eyJ[\w-]{15,}\.[\w-]+\.|Bearer\s+[\w-]{20,}", path.read_bytes()
            ):
                raise ValueError(f"Проверьте содержимое {path.name}: возможный секрет")
            archive.write(path, "UX-Diff/" + path.relative_to(ROOT).as_posix())
    temp.replace(destination)
    print(destination)


if __name__ == "__main__":
    main()
