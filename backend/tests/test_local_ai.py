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
from growthdesk.ollama import OllamaLocal
from growthdesk.scenarios import run_scenarios
from growthdesk.server import Service


class LocalAITests(unittest.TestCase):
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

    def test_results_never_reach_ollama_without_one_time_preview(self):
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
                with self.assertRaisesRegex(ValueError, "Preview"):
                    service.ask_ollama("local", "Explain", "unapproved")
                prepared = service.prepare_ollama_share(["results"])
                self.assertIn("results", prepared["preview"])
                self.assertEqual(len(received), 1)  # preview does not send
                event.clear()
                service.ask_ollama("local", "Explain these results", prepared["id"])
                self.assertTrue(event.wait(2))
                self.assertIn("results", received[-1])
                with self.assertRaisesRegex(ValueError, "Preview"):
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


if __name__ == "__main__":
    unittest.main()
