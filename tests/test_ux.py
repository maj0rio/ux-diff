import json
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from ux import connect, plan, worker
from uxdiff.engine import (
    ROOT,
    SNAPSHOT,
    decide,
    execute,
    observe,
    prepare,
    session,
    usage,
    verify,
)
from uxdiff.report import analyze, compare, dataset, render

CFG = json.loads((ROOT / "scenarios" / "afisha.json").read_text())


class Metrics(unittest.TestCase):
    def test_paired(self):
        rows = [
            {
                "rep": i,
                "profile": "p",
                "mode": "compact",
                "version": v,
                "status": "success" if (i >= 8 if v == "A" else i != 8) else "failed",
            }
            for i in range(50)
            for v in "AB"
        ]
        self.assertEqual(compare(rows, "compact")["code"], 0)
        for row in rows:
            row["version"] = "A" if row["version"] == "B" else "B"
        self.assertEqual(compare(rows, "compact")["code"], 1)
        self.assertAlmostEqual(compare(rows, "compact")["p"], 10 / 512)
        self.assertEqual(compare(rows[:-1], "compact")["code"], 2)
        self.assertEqual(compare(rows[:-2], "compact")["code"], 2)
        rows[0]["status"] = "api_error"
        self.assertEqual(compare(rows, "compact")["code"], 2)

    def test_usage(self):
        self.assertEqual(
            usage(
                [
                    {
                        "usage": {
                            "prompt_tokens": 5,
                            "completion_tokens": 2,
                            "total_tokens": 7,
                        }
                    },
                    {"usage": None},
                ]
            ),
            (5, 2, 1),
        )

    def test_prompts(self):
        with patch("uxdiff.engine.ask") as ask:
            for view in (None, "Текст {не переменная}"):
                decide(None, CFG, "Поиск", [], "step.png", view, 2)
                _, _, prompt, schema, images = ask.call_args.args
                self.assertIn(CFG["goal"], prompt)
                self.assertNotIn("#fav", prompt)
                self.assertIn("x" if view is None else "id", schema)
                self.assertEqual(len(images), int(view is None))
                if view:
                    self.assertIn(view, prompt)

    def test_attempt_cost_and_analyst_reference(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = {
                "id": 1,
                "version": "A",
                "profile": "Поиск",
                "mode": "compact",
                "rep": 0,
                "folder": "1/latest",
                "status": "failed",
            }
            for folder in ["1/latest", "1/old", "compact"]:
                dest = root / folder
                dest.mkdir(parents=True)
                (dest / "calls.jsonl").write_text(
                    json.dumps({"usage": {"prompt_tokens": 10, "completion_tokens": 2}})
                )
            (root / "1/latest/steps.jsonl").write_text(
                json.dumps(
                    {
                        "step": 1,
                        "action": {"action": "done"},
                        "label": "done",
                        "screen": "1.png",
                    }
                )
            )
            info = dataset(root, CFG, [job])
            self.assertEqual(info["sessions"][0]["input"], 20)
            self.assertEqual(info["modes"]["compact"]["cost"]["input"], 10)
            with (
                patch(
                    "uxdiff.report.ask",
                    return_value={"session": 1, "step": 999, "summary": "bad"},
                ),
                self.assertRaises(ValueError),
            ):
                analyze(root, CFG, [job])

    def test_plan_rejects_missing_version_before_creating_queue(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "new"
            with self.assertRaisesRegex(ValueError, "urls.unknown"):
                plan(root, CFG, ["unknown"], ["compact"], 1)
            self.assertFalse(root.exists())

    def test_queue(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo"
            plan(root, CFG, ["A", "B"], ["compact"], 250)
            db = connect(root)
            self.assertEqual(
                db.execute("select count(*) from jobs").fetchone()[0], 1000
            )
            db.execute("update jobs set status='success' where id<1000")
            db.execute("update jobs set status='running' where id=1000")
            with patch("ux.session", return_value="failed") as mock:
                from argparse import Namespace

                from ux import run

                with patch("uxdiff.report.render"):
                    run(root, Namespace(command="run", workers=1))
                worker(root, CFG)
                self.assertEqual(
                    db.execute("select status from jobs where id=1000").fetchone()[0],
                    "failed",
                )
                self.assertEqual(mock.call_count, 1)
            db.close()


class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Поднимаем настоящий HTTP-сервер на свободном порту только для тестов.
        handler = partial(SimpleHTTPRequestHandler, directory=str(ROOT / "sites"))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def tearDown(self):
        for c in self.browser.contexts:
            c.close()

    def scenario(self, name):
        cfg = json.loads((ROOT / "scenarios" / f"{name}.json").read_text())

        def local(url):
            return (
                urlsplit(url)
                ._replace(netloc=f"127.0.0.1:{self.server.server_port}")
                .geturl()
            )

        cfg["url"] = local(cfg["url"])
        cfg["urls"] = {v: local(url) for v, url in cfg.get("urls", {}).items()}
        return cfg

    def test_custom_site_and_viewport(self):
        cfg = self.scenario("tracker")
        cfg["viewport"] = {"width": 700, "height": 520}
        cfg["urls"]["preview"] = cfg["url"]
        page = prepare(self.browser, cfg, "preview")
        self.assertEqual(page.viewport_size, cfg["viewport"])
        self.assertEqual(
            execute(page, {"action": "click", "x": 701, "y": 10}, []), "outside"
        )
        with patch("uxdiff.engine.ask") as ask:
            decide(None, cfg, "Новичок", [], "step.png", None, 1)
            self.assertIn("700x520", ask.call_args.args[2])

    def test_filters(self):
        page = prepare(self.browser, self.scenario("afisha"), "B")
        self.assertNotIn("Фильтры", observe(page, page.evaluate(SNAPSHOT)))
        page.locator("#filter").click()
        self.assertEqual(page.evaluate(SNAPSHOT)[3]["state"], "unchecked")
        page.locator("#free").check()
        self.assertEqual(page.evaluate(SNAPSHOT)[3]["state"], "checked")
        self.assertFalse(
            page.evaluate(
                "async()=>{try{await fetch('https://elsewhere.test/');return true}catch{return false}}"
            )
        )

    def test_false_positive_and_isolation(self):
        for version, want in [("A", True), ("broken", False)]:
            page = prepare(self.browser, self.scenario("afisha"), version)
            self.assertEqual(page.evaluate("localStorage.getItem('saved')"), None)
            page.locator("article").nth(7).locator("button").click()
            self.assertTrue(page.get_by_text("✓ Сохранено").is_visible())
            self.assertEqual(verify(page, CFG["verify"]), want)

    def test_external_tracker(self):
        with TemporaryDirectory() as tmp:
            cfg = self.scenario("tracker")
            actions = iter(
                [
                    ("click", 0, ""),
                    ("type", 0, "Подготовить отчёт 1-1"),
                    ("type", 1, "2027-05-16"),
                    ("click", 2, ""),
                    ("done", 0, ""),
                ]
            )

            def script(*args):
                kind, i, value = next(actions)
                return {"action": kind, "id": i, "value": value}

            job = {"profile": "Новичок", "mode": "compact", "version": "A", "rep": 0}
            self.assertEqual(
                session(self.browser, Path(tmp), cfg, job, script), "success"
            )

    def test_confirmation_does_not_save_until_committed(self):
        cfg = self.scenario("save")
        for version, commit, expected in [
            ("A", False, True),
            ("B", False, False),
            ("B", True, True),
        ]:
            page = prepare(self.browser, cfg, version)
            page.locator("article").first.locator("button").click()
            if commit:
                page.get_by_text("Подтвердить").click()
            self.assertEqual(verify(page, cfg["verify"]), expected)

    def test_form_controls_and_stale_target(self):
        page = self.browser.new_page()
        page.set_content(
            '<input type="date"><select><option>Low</option><option>High</option></select><button>OK</button><input type="password" value="secret">'
        )
        controls = page.evaluate(SNAPSHOT)
        self.assertNotIn("secret", observe(page, controls))
        self.assertEqual(len(controls), 3)
        execute(page, {"action": "type", "id": 0, "value": "2027-05-16"}, controls)
        self.assertEqual(page.locator("[type=date]").input_value(), "2027-05-16")
        execute(page, {"action": "choose", "id": 1, "value": "High"}, controls)
        self.assertEqual(page.locator("select").input_value(), "High")
        self.assertEqual(
            execute(page, {"action": "key", "value": "Control+L"}, controls),
            "invalid key",
        )
        page.locator("button").evaluate('el=>el.textContent="Changed"')
        self.assertEqual(
            execute(page, {"action": "click", "id": 2, "value": ""}, controls),
            "stale id",
        )
        page.close()

    def test_board_wait_and_same_row_verification(self):
        cfg = json.loads(json.dumps(self.scenario("board")).replace("{session}", "abc"))
        page = prepare(self.browser, cfg, "A")
        page.evaluate("""() => localStorage.setItem('board', JSON.stringify([
          {task:'Сверить план abc',due:'2027-05-10',priority:'Высокий'},
          {task:'Другая',due:'2027-05-16',priority:'Высокий'}]))""")
        self.assertFalse(verify(page, cfg["verify"]))
        page.evaluate(
            """() => {const rows=JSON.parse(localStorage.board);rows[0].due='2027-05-16';localStorage.board=JSON.stringify(rows)}"""
        )
        self.assertTrue(verify(page, cfg["verify"]))
        page.close()

    def test_vision_typing_outside_input_is_a_miss(self):
        page = prepare(self.browser, self.scenario("tracker"), "A")
        page.mouse.click(215, 174)
        page.mouse.click(378, 196)
        cmd = {"action": "type", "x": 0, "y": 0, "value": "sample"}
        self.assertEqual(execute(page, cmd, []), "промах")
        self.assertEqual(page.locator("input").first.input_value(), "")

    def test_wrong_time(self):
        page = prepare(self.browser, self.scenario("afisha"), "A")
        page.locator("article").first.locator("button").click()
        self.assertFalse(verify(page, CFG["verify"]))

    def test_pulsar_chart_and_journal(self):
        cfg = self.scenario("pulsar")
        for version in ("A", "B"):
            with self.subTest(version=version):
                page = prepare(self.browser, cfg, version)
                self.assertEqual(
                    "Пики: 2, 6, 10 с" in page.inner_text("body"), version == "B"
                )
                page.get_by_text("Выбрать Маяк").click()
                self.assertFalse(verify(page, cfg["verify"]))
                for name in ("Маяк", "Кедр"):
                    page.get_by_text(f"Выбрать {name}").click()
                    page.locator("#save").click()
                    self.assertEqual(verify(page, cfg["verify"]), name == "Маяк")
                page.context.close()

    def test_report_queue_and_partial_usage(self):
        cfg = self.scenario("tracker")
        jobs = [
            {
                "id": i,
                "mode": m,
                "status": "queued",
                "folder": None,
                "version": "A",
                "profile": "Новичок",
                "rep": 0,
            }
            for i, m in enumerate(("vision", "compact"), 1)
        ]
        page = self.browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(3000)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            url = (root / "index.html").as_uri()
            render(root, cfg, jobs)
            page.goto(url)
            self.assertIn("не запущена", page.inner_text("#headline"))
            self.assertFalse(page.is_visible("#stats"))
            for job, status in zip(jobs, ["api_error", "success"]):
                job.update(status=status, folder=f"{job['id']}/test")
                folder = root / job["folder"]
                folder.mkdir(parents=True)
                usage = {"usage": {"prompt_tokens": 30, "completion_tokens": 2}}
                (folder / "calls.jsonl").write_text(json.dumps(usage) + "\n")
            with (root / "1/test/calls.jsonl").open("a") as f:
                f.write('{"usage":null}\n')
            render(root, cfg, jobs)
            page.reload()
            self.assertIn("Vision 0/1, Compact 1/1", page.inner_text("#headline"))
            self.assertIn("≥ 32", page.inner_text("#chart"))
            self.assertNotIn("%", page.inner_text("#headline"))
            self.assertTrue(page.evaluate("document.body.scrollWidth <= innerWidth"))
            page.locator(".strip .bad").click()
            page.wait_for_selector("dialog[open]")
            self.assertIn("Ошибка API", page.inner_text("#attempt"))
            self.assertFalse(page.is_visible("#image"))

    def test_report_and_session(self):
        actions = iter([("type", 1, "урбанистов"), ("click", 3, ""), ("done", 0, "")])

        def script(*args):
            kind, i, value = next(actions)
            return {"action": kind, "id": i, "value": value}

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "1" / "test"
            folder.mkdir(parents=True)
            job = {
                "profile": "Поиск",
                "mode": "compact",
                "version": "A",
                "id": 1,
                "rep": 0,
                "folder": "1/test",
            }
            cfg = self.scenario("afisha")
            job["status"] = session(self.browser, folder, cfg, job, script)
            self.assertEqual(job["status"], "success")
            render(root, cfg, [job])
            page = self.browser.new_page()
            page.goto((root / "index.html").as_uri())
            page.set_default_timeout(3000)
            page.locator(".preview").click()
            page.wait_for_selector("dialog[open]")
            self.assertTrue(
                page.locator("#image").get_attribute("src").endswith("3.png")
            )
            page.keyboard.press("Escape")
            page.wait_for_selector("dialog", state="hidden")
            page.locator('nav a[href="#paths"]').click()
            page.locator("#profile").select_option(label="Поиск")
            self.assertEqual(page.locator(".edge").count(), 4)
            page.locator(".edge").first.click()
            page.locator("#evidence a").first.click()
            page.wait_for_selector("dialog[open]")
            self.assertEqual(page.locator("#steps button").count(), 5)
            page.get_by_text("После перезагрузки", exact=True).first.click()
            self.assertTrue(
                page.locator("#image").get_attribute("src").endswith("check.png")
            )
            self.assertTrue(
                page.locator("#image").evaluate(
                    "async img=>{await img.decode();return img.naturalWidth===960}"
                )
            )


if __name__ == "__main__":
    unittest.main()
