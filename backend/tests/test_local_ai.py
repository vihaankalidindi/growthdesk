"""Privacy, opt-in feed, and scenario guarantees for the local assistant."""
from datetime import date, timedelta
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import json
import tempfile
import unittest

from growthdesk.data import Bar
from growthdesk.feeds import FeedCache
from growthdesk.ollama import OllamaLocal, OllamaError
from growthdesk.scenarios import run_scenarios
from growthdesk.server import Service
from growthdesk.decision_notes import historical_decision_notes
from growthdesk.paper import PaperFill


class LocalAITests(unittest.TestCase):
    def test_reasoning_only_answer_explains_output_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "server.json"
            config.write_text('{"disable_ollama_cloud": true}')
            client = OllamaLocal(config_path=config)
            sent = []

            def response(method, path, payload=None, timeout=5):
                if path == "/api/tags":
                    return {"models": [{"name": "deepseek-r1:14b", "size": 1000}]}
                sent.append(payload)
                return {"message": {"thinking": "analysis only", "content": ""}}

            client._request = response
            with self.assertRaisesRegex(OllamaError, "reasoning"):
                client.chat("deepseek-r1:14b", "Explain the dated risk review", {"portfolio": {}})
            self.assertIs(sent[0]["think"], False)
            self.assertGreater(sent[0]["options"]["num_predict"], 600)

    def test_ollama_config_preserves_existing_values_and_models_are_local(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / ".ollama/server.json"
            config.parent.mkdir()
            config.write_text('{"other_option": 7}')
            ollama = OllamaLocal(config_path=config)
            self.assertFalse(ollama.local_only_enabled())
            ollama.configure_local_only()
            self.assertEqual(json.loads(config.read_text()),
                             {"other_option": 7, "disable_ollama_cloud": True})
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
            ollama._request = lambda *args, **kwargs: {"models": [
                {"name": "local:latest", "size": 200},
                {"name": "cloud:cloud", "size": 200},
                {"name": "remote-cloud", "size": 200},
                {"name": "not-downloaded", "size": 0}]}
            self.assertEqual(ollama.models(), ["local:latest"])

    def test_results_only_reach_ollama_after_explicit_ask(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            service = Service(root / "data", root / "reports", Path(__file__).parent)
            received = []
            event = Event()

            class FakeOllama:
                def local_only_enabled(self):
                    return True

                def chat(self, model, question, context):
                    received.append(context)
                    event.set()
                    return "Explained the supplied snapshot."

            service.ollama = FakeOllama()
            try:
                service.ask_ollama("local", "Explain this")
                self.assertTrue(event.wait(2))
                self.assertEqual(received, [{}])
                deadline = monotonic() + 2
                while service.ollama_result()["status"] == "working" and monotonic() < deadline:
                    sleep(0.01)
                self.assertEqual(service.ollama_result()["status"], "done")
                with self.assertRaisesRegex(ValueError, "Click Ask again"):
                    service.ask_ollama("local", "Explain", "unapproved")
                prepared = service.prepare_ollama_share(["results"])
                self.assertIn("results", prepared["preview"])
                self.assertEqual(len(received), 1)  # preview does not send
                compact = service.prepare_ollama_share(["results"], include_preview=False)
                self.assertNotIn("preview", compact)
                self.assertEqual(len(received), 1)  # selecting sections alone does not send
                event.clear()
                service.ask_ollama("local", "Explain these results", compact["id"])
                self.assertTrue(event.wait(2))
                self.assertIn("results", received[-1])
                deadline = monotonic() + 2
                while service.ollama_result()["status"] == "working" and monotonic() < deadline:
                    sleep(0.01)
                saved = service.save_ollama_note()["note"]
                self.assertIn("Explained", saved["note"])
                lessons = service.prepare_ollama_share(["lessons"])["preview"]["lessons"]
                self.assertEqual(len(lessons["saved_model_notes"]), 1)
                self.assertEqual(lessons["historical_paper"], [])
                with self.assertRaisesRegex(ValueError, "Click Ask again"):
                    service.ask_ollama("local", "Again", prepared["id"])
            finally:
                service.close()

    def test_feed_cache_only_fetches_enabled_sources_and_preserves_last_good_copy(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []

            def fetch(url):
                calls.append(url)
                if len(calls) == 2:
                    raise TimeoutError("offline")
                return [{"title": "Official notice", "url": url}]

            cache = FeedCache(Path(directory) / "feeds.json", fetcher=fetch)
            self.assertEqual(cache.snapshot([])["sources"][0]["items"], [])
            cache.refresh(["nasdaq_halts"])
            self.assertEqual(len(calls), 1)
            self.assertFalse(cache.due(["nasdaq_halts"]))
            cache.refresh(["nasdaq_halts"])
            source = cache.snapshot(["nasdaq_halts"])["sources"][0]
            self.assertEqual(source["items"][0]["title"], "Official notice")
            self.assertIn("unavailable", source["error"])
            self.assertEqual(cache.model_context([]), [])
            with self.assertRaisesRegex(ValueError, "approved"):
                cache.refresh(["unknown"])

    def test_scenario_comparison_is_seeded_and_cannot_exceed_position_cap(self):
        days = [date(2022, 1, 1) + timedelta(days=index) for index in range(520)]
        histories = {}
        for symbol, slope in [("SPY", 0.08), ("QQQ", 0.10), ("AAPL", 0.12)]:
            bars = []
            for index, day in enumerate(days):
                close = 100 + slope * index + ((index % 19) - 9) * 0.15
                bars.append(Bar(day.isoformat(), close, close * 1.01,
                                close * 0.99, close, 2_000_000))
            histories[symbol] = bars
        first = run_scenarios(histories, "AAPL", paths=100)
        second = run_scenarios(histories, "AAPL", paths=100)
        self.assertEqual(first, second)
        self.assertEqual(first["paths"], 100)
        self.assertEqual(set(first["options"]), {"cash", "SPY", "QQQ", "AAPL"})
        self.assertEqual(first["highest_median"], max(
            first["options"], key=lambda name: first["options"][name]["median_return"]))
        for option in first["options"].values():
            self.assertLessEqual(option["portfolio_weight"], 0.10)
        self.assertIn("not probabilities", first["note"])

    def test_historical_paper_notes_explain_entry_and_review_closed_loss(self):
        common = dict(strategy="dual_momentum", decision_date="2025-01-02",
                      symbol="SPY", requested_units=2, filled_units=2,
                      stop_loss=90, target_price=120, sizing_reason="ATR sized",
                      assumed_slippage=0.2, commission=0, regulatory_fee=0,
                      partial=False)
        entry = PaperFill(order_id="entry", signal="positive 252-session momentum",
                          fill_date="2025-01-03", side="buy", price=100, **common)
        exit_fill = PaperFill(order_id="exit", signal="protective ATR stop",
                              fill_date="2025-01-15", side="sell", price=89,
                              realized_pnl=-22, holding_sessions=12, **common)
        notes = historical_decision_notes([entry, exit_fill])
        self.assertEqual([note["kind"] for note in notes], ["entry", "exit"])
        self.assertIn("lost $22.00", notes[1]["review"])
        self.assertIn("test", notes[1]["review"].lower())
        self.assertNotIn("1.2 shares", json.dumps(notes))


if __name__ == "__main__":
    unittest.main()
