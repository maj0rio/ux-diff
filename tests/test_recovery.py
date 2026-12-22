import io
import json
from argparse import Namespace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.error import HTTPError

import ux
from uxdiff import engine


class RecoveryTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / ".env").write_text(
            f"LLM_BASE_URL={engine.PROXY}\nLLM_API_KEY=test"
        )
        self.enterContext(patch.object(engine, "ROOT", self.root))
        self.sleep = self.enterContext(patch.object(engine.time, "sleep"))
        self.open = self.enterContext(
            patch.object(engine.http, "build_opener")
        ).return_value.open

    def test_gateway_retry_retains_missing_usage(self):
        data = {
            "usage": {"prompt_tokens": 23, "completion_tokens": 5},
            "choices": [{"message": {"content": '{"action":"done"}'}}],
        }
        self.open.side_effect = [
            HTTPError("test", 502, "gateway", {}, None),
            io.BytesIO(json.dumps(data).encode()),
        ]
        result = engine.ask(self.root, "test", "query", {"action": {"type": "string"}})
        self.assertEqual(result["action"], "done")
        self.sleep.assert_called_once_with(1)
        self.assertEqual(
            engine.usage(engine.records(self.root / "calls.jsonl")), (23, 5, 1)
        )

    def test_limited_retries(self):
        for code, count in [(502, 3), (401, 1)]:
            self.open.reset_mock()
            self.open.side_effect = HTTPError("test", code, "error", {}, None)
            with self.assertRaises(engine.ModelError):
                engine.ask(self.root, "test", "query", {})
            self.assertEqual(self.open.call_count, count)

    def test_retry_only_technical_failures_and_queue(self):
        root = self.root / "batch"
        cfg = json.loads(
            (Path(__file__).parents[1] / "scenarios/tracker.json").read_text()
        )
        ux.plan(root, cfg, ["A"], ["vision", "compact"], 3)
        db = ux.connect(root)
        self.addCleanup(db.close)
        statuses = [
            "browser_error",
            "success",
            "api_error",
            "api_error",
            "failed",
            "queued",
        ]
        db.executemany(
            "UPDATE jobs SET status=? WHERE id=?",
            [(s, i) for i, s in enumerate(statuses, 1)],
        )
        with patch("ux.session", return_value="success") as mock:
            ux.run(root, Namespace(command="run", workers=1, retry_errors=True))
        self.assertEqual(
            [call.args[3]["id"] for call in mock.call_args_list], [1, 3, 4, 6]
        )
