"""Top Pick evidence, consent, local-model bounds, and stale-result handling."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import json
from unittest.mock import patch

import httpx

from growthdesk_advisor.advisor import AdviceUnavailable, OllamaModel, candidates_for, render_pick
from growthdesk_advisor.analysis import analyze
from growthdesk_advisor.app import create_app


NOW = datetime(2026, 12, 8, 17, tzinfo=timezone.utc)
PROFILE = {"risk_comfort": "medium", "horizon_years": 10, "growth_goal": "Grow over time",
           "max_position_pct": "60", "max_sector_pct": "75"}


def quote(ticker: str, price: str, sector: str = "Technology", now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    return {"ticker": ticker, "provider": "fixture", "price": price, "previous_close": price,
            "as_of": now.isoformat(), "is_real_time": True, "sector": sector,
            "dividend_yield_pct": None, "analyst_target": None,
            "earnings_date": None, "headlines": [], "bars": []}


def cached(payload: dict, now: datetime = NOW) -> dict:
    return {"payload": payload, "fetched_at": now.isoformat(), "last_error": None, "error_at": None}


class CandidateTests(unittest.TestCase):
    def test_trim_uses_recorded_weight_and_shares_with_tax_caveat(self):
        holdings = [{"ticker": "AAPL", "shares": "2", "cost_basis": "80"},
                    {"ticker": "MSFT", "shares": "1", "cost_basis": None}]
        market = {"AAPL": cached(quote("AAPL", "120", now=NOW)),
                  "MSFT": cached(quote("MSFT", "60", "Healthcare", NOW))}
        result = analyze(holdings, market, PROFILE, NOW)
        picks = candidates_for(holdings, result, PROFILE, NOW)
        self.assertEqual(picks[0]["id"], "trim:AAPL")
        self.assertEqual(picks[0]["size_shares"], "0.500000")
        self.assertIn("tax treatment is unknown", picks[0]["tax_note"])
        self.assertEqual(picks[-1]["id"], "hold:portfolio")
        self.assertIn("80.00%", render_pick(picks[0])["explanation"])
        self.assertIn("selling may create taxes", render_pick(picks[0], ["taxes"])["explanation"])

    def test_sector_limit_can_produce_a_review_choice(self):
        holdings = [{"ticker": "AAPL", "shares": "1", "cost_basis": None},
                    {"ticker": "MSFT", "shares": "1", "cost_basis": None},
                    {"ticker": "JNJ", "shares": "1", "cost_basis": None}]
        profile = {**PROFILE, "max_position_pct": "80", "max_sector_pct": "50"}
        market = {"AAPL": cached(quote("AAPL", "40", now=NOW)),
                  "MSFT": cached(quote("MSFT", "40", now=NOW)),
                  "JNJ": cached(quote("JNJ", "20", "Healthcare", NOW))}
        result = analyze(holdings, market, profile, NOW)
        picks = candidates_for(holdings, result, profile, NOW)
        self.assertEqual(picks[0]["id"], "sector:AAPL")
        self.assertIn("Technology", render_pick(picks[0])["explanation"])

    def test_missing_or_old_market_data_blocks_advice(self):
        holdings = [{"ticker": "AAPL", "shares": "1", "cost_basis": None}]
        with self.assertRaises(AdviceUnavailable):
            candidates_for(holdings, analyze(holdings, {}, PROFILE, NOW), PROFILE, NOW)
        old = NOW - timedelta(days=5)
        market = {"AAPL": cached(quote("AAPL", "100", now=old), old)}
        with self.assertRaises(AdviceUnavailable):
            candidates_for(holdings, analyze(holdings, market, PROFILE, NOW), PROFILE, NOW)

    def test_cash_changes_weights_and_incomplete_portfolio_blocks_advice(self):
        holdings = [{"ticker": "AAPL", "shares": "2", "cost_basis": None}]
        market = {"AAPL": cached(quote("AAPL", "120", now=NOW))}
        result = analyze(holdings, market, PROFILE, NOW, cash_balance="260")
        self.assertEqual(result["portfolio_value"], "500")
        self.assertEqual(result["positions"][0]["weight_pct"], "48.00")
        self.assertEqual(candidates_for(holdings, result, PROFILE, NOW)[0]["action"], "hold")
        with self.assertRaises(AdviceUnavailable):
            candidates_for(holdings, result, PROFILE, NOW, portfolio_confirmed=False)

    def test_oversized_and_unknown_models_are_excluded(self):
        payload = {"models": [
            {"name": "qwen:9b", "details": {"parameter_size": "9.3B"}},
            {"name": "deepseek:14b", "details": {"parameter_size": "14.8B"}},
            {"name": "unknown:latest", "details": {}},
            {"name": "small:latest", "details": {"parameter_size": "900M"}}]}
        self.assertEqual([item["name"] for item in OllamaModel.eligible_models(payload)],
                         ["qwen:9b", "small:latest"])
        with self.assertRaises(AdviceUnavailable):
            OllamaModel.parse_choice('{"selected_id":"sell:FAKE","focus":[]}', [{"id": "hold:portfolio"}])


class FixtureMarket:
    name = "fixture"

    async def fetch(self, ticker: str) -> dict:
        return quote(ticker, "100", "Technology")


class FixtureModel:
    def __init__(self):
        self.calls = 0
        self.fail = False
        self.on_choose = None

    async def models(self) -> list[dict]:
        return [{"name": "small:8b", "parameters_b": 8}]

    async def choose(self, model: str, candidates: list[dict], profile: dict):
        self.calls += 1
        if self.on_choose:
            self.on_choose()
        if self.fail:
            raise AdviceUnavailable("Model offline; rules result shown.")
        return "hold:portfolio", ["uncertainty"]


class AdvisorAPITests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.model = FixtureModel()
        self.app = create_app(Path(self.temp.name) / "portfolio.sqlite", allowed_hosts={"testserver"},
                              provider=FixtureMarket(), advisor_model=self.model)
        self.headers = {"X-CSRF-Token": self.app.state.csrf}

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()

    def tearDown(self):
        self.app.state.store.close()
        self.temp.cleanup()

    async def setup_portfolio(self):
        await self.client.post("/api/profile", json=PROFILE, headers=self.headers)
        await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "2", "cost_basis": "80"},
                               headers=self.headers)
        await self.client.post("/api/market/refresh", headers=self.headers)
        await self.client.put("/api/portfolio/meta", json={"cash_balance": "0", "complete": True},
                              headers=self.headers)

    async def test_rules_only_default_never_calls_model_and_exposes_evidence(self):
        await self.setup_portfolio()
        response = await self.client.post("/api/advisor/generate", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        result = response.json()["advisor"]
        self.assertEqual(result["source"], "rules only")
        self.assertEqual(self.model.calls, 0)
        self.assertEqual(result["top_pick"]["action"], "trim")
        self.assertEqual(result["top_pick"]["evidence"]["weight_pct"], "100.00")
        self.assertEqual((await self.client.get("/api/state")).json()["advisor_status"], "ready")

    async def test_consent_model_choice_persist_invalidate_and_revoke(self):
        await self.setup_portfolio()
        await self.client.put("/api/advisor/settings", json={"model": "small:8b", "share_enabled": True},
                              headers=self.headers)
        generated = (await self.client.post("/api/advisor/generate", headers=self.headers)).json()["advisor"]
        self.assertEqual(self.model.calls, 1)
        self.assertEqual(generated["top_pick"]["action"], "hold")
        self.assertEqual(generated["source"], "local Ollama model, bounded by rules")
        state = (await self.client.get("/api/state")).json()
        self.assertEqual(state["advisor_settings"]["model"], "small:8b")
        self.assertTrue(state["advisor_settings"]["share_enabled"])
        await self.client.post("/api/holdings", json={"ticker": "MSFT", "shares": "1"}, headers=self.headers)
        state = (await self.client.get("/api/state")).json()
        self.assertEqual(state["advisor_status"], "outdated")
        self.assertIsNone(state["advisor"])
        await self.client.put("/api/advisor/settings", json={"model": "small:8b", "share_enabled": False},
                              headers=self.headers)
        self.assertIsNone(self.app.state.store.advisor_result())

    async def test_unavailable_model_falls_back_with_clear_label(self):
        await self.setup_portfolio()
        await self.client.put("/api/advisor/settings", json={"model": "small:8b", "share_enabled": True},
                              headers=self.headers)
        self.model.fail = True
        result = (await self.client.post("/api/advisor/generate", headers=self.headers)).json()["advisor"]
        self.assertEqual(result["source"], "rules only")
        self.assertIn("offline", result["ai_status"])

    async def test_revoke_during_model_check_does_not_save_result(self):
        await self.setup_portfolio()
        await self.client.put("/api/advisor/settings", json={"model": "small:8b", "share_enabled": True},
                              headers=self.headers)
        self.model.on_choose = lambda: self.app.state.store.save_advisor_settings("small:8b", False)
        response = await self.client.post("/api/advisor/generate", headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertIsNone(self.app.state.store.advisor_result())


class OllamaWireTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_400_retries_without_think_and_accepts_only_known_id(self):
        requests = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path == "/api/tags":
                return httpx.Response(200, json={"models": [
                    {"name": "small:8b", "details": {"parameter_size": "8.2B"}},
                    {"name": "large:14b", "details": {"parameter_size": "14.0B"}}]})
            body = json.loads(request.content)
            if "think" in body:
                return httpx.Response(400, json={"error": "unsupported think flag"})
            return httpx.Response(200, json={"message": {
                "content": '{"selected_id":"hold:portfolio","focus":["uncertainty"]}'}})

        transport = httpx.MockTransport(handler)
        original = httpx.AsyncClient

        def client_factory(**kwargs):
            return original(transport=transport, **kwargs)

        choices = [{"id": "hold:portfolio", "action": "hold", "ticker": None,
                    "size_shares": "0", "confidence": "low",
                    "evidence": {"recorded_holdings_value": "100"}, "tax_note": "No sale."}]
        with patch("growthdesk_advisor.advisor.httpx.AsyncClient", side_effect=client_factory):
            model = OllamaModel()
            self.assertEqual((await model.choose("small:8b", choices, PROFILE))[0], "hold:portfolio")
            with self.assertRaises(AdviceUnavailable):
                await model.choose("large:14b", choices, PROFILE)
        posts = [request for request in requests if request.url.path == "/api/chat"]
        self.assertEqual(len(posts), 2)
        self.assertIn("think", json.loads(posts[0].content))
        self.assertNotIn("think", json.loads(posts[1].content))
        self.assertNotIn(PROFILE["growth_goal"], posts[1].content.decode())


if __name__ == "__main__":
    unittest.main()
