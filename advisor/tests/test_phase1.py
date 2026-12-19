"""Phase 1 behavior: honest dashboard, atomic imports, private mutations."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
from growthdesk_advisor.app import create_app
from growthdesk_advisor import run


class Phase1Tests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / "portfolio.sqlite"
        self.app = create_app(self.path, allowed_hosts={"testserver"})
        self.headers = {"X-CSRF-Token": self.app.state.csrf}

    async def asyncSetUp(self):
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                                        base_url="http://testserver")

    async def asyncTearDown(self):
        await self.client.aclose()

    def tearDown(self):
        self.app.state.store.close()
        self.temp.cleanup()

    async def test_first_run_has_no_fabricated_value_or_recommendation(self):
        state = (await self.client.get("/api/state")).json()
        self.assertEqual(state["build_id"], "growthdesk-advisor-1.0.0")
        self.assertIsNone(state["summary"]["portfolio_value"])
        self.assertIsNone(state["summary"]["top_pick"])
        self.assertIsNone(state["profile"])
        self.assertEqual(state["holdings"], [])

    async def test_profile_and_fractional_holding_persist_and_edit(self):
        profile = {"risk_comfort": "medium", "horizon_years": 12,
                   "growth_goal": "Long-term growth", "max_position_pct": "10",
                   "max_sector_pct": "25"}
        self.assertEqual((await self.client.post("/api/profile", json=profile,
                                                headers=self.headers)).status_code, 200)
        created = await self.client.post("/api/holdings", json={"ticker": "brk.b", "shares": "1.25",
                                                               "cost_basis": "400"}, headers=self.headers)
        self.assertEqual(created.status_code, 200)
        holding_id = created.json()["holding"]["id"]
        changed = await self.client.put(f"/api/holdings/{holding_id}",
                                        json={"ticker": "BRK.B", "shares": "1.5",
                                              "cost_basis": "410"}, headers=self.headers)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual((await self.client.get("/api/state")).json()["summary"]["known_cost_basis_total"], "615.0")
        self.assertEqual((await self.client.post("/api/holdings", json={"ticker": "AAPL", "shares": "1"},
                                                 headers=self.headers)).status_code, 200)
        self.assertFalse((await self.client.get("/api/state")).json()["summary"]["cost_basis_complete"])
        reopened = create_app(self.path, allowed_hosts={"testserver"})
        try:
            self.assertEqual(reopened.state.store.profile()["growth_goal"], "Long-term growth")
            self.assertEqual(len(reopened.state.store.holdings()), 2)
        finally:
            reopened.state.store.close()

    async def test_csv_import_is_all_or_nothing_and_never_overwrites(self):
        invalid = "ticker,shares,cost_basis\nAAPL,1.2,100\nMSFT,nope,200\n"
        response = await self.client.post("/api/holdings/import", json={"csv_text": invalid},
                                          headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertEqual((await self.client.get("/api/state")).json()["holdings"], [])
        good = "ticker,shares,cost_basis\nAAPL,1.2,100\nBRK.B,0.5,\n"
        self.assertEqual((await self.client.post("/api/holdings/import", json={"csv_text": good},
                                                 headers=self.headers)).json()["imported"], 2)
        self.assertEqual((await self.client.post("/api/holdings/import", json={"csv_text": good},
                                                 headers=self.headers)).status_code, 409)
        self.assertEqual(len((await self.client.get("/api/state")).json()["holdings"]), 2)

    async def test_host_and_csrf_protect_private_mutations(self):
        body = {"ticker": "AAPL", "shares": "1"}
        self.assertEqual((await self.client.post("/api/holdings", json=body)).status_code, 403)
        self.assertEqual((await self.client.get("/api/state", headers={"Host": "evil.example"})).status_code, 400)
        self.assertEqual((await self.client.post("/api/holdings", json=body,
                                                 headers=self.headers)).status_code, 200)
        self.assertEqual((await self.client.get("/api/orders")).status_code, 404)
        self.assertEqual((await self.client.get("/assets/app-icon.png")).status_code, 200)

    async def test_csv_import_accepts_excel_utf8_bom(self):
        response = await self.client.post(
            "/api/holdings/import",
            json={"csv_text": "\ufeffticker,shares,cost_basis\nAAPL,1.2,100\n"},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["imported"], 1)


class LauncherTests(unittest.TestCase):
    def test_opening_an_existing_local_service_does_not_start_a_second_one(self):
        with patch("sys.argv", ["advisor", "--open"]), \
             patch.object(run, "_advisor_running", return_value=True) as running, \
             patch.object(run, "_open_dashboard") as open_dashboard, \
             patch.object(run, "create_app") as create:
            run.main()
        running.assert_called_once_with("http://127.0.0.1:8766")
        open_dashboard.assert_called_once_with("http://127.0.0.1:8766")
        create.assert_not_called()


class EmbeddedAdvisorTests(unittest.IsolatedAsyncioTestCase):
    async def test_cookie_is_issued_only_to_authorized_native_window_and_mutations_need_csrf(self):
        with TemporaryDirectory() as directory:
            token = "test-" + "a" * 40
            app = create_app(Path(directory) / "data.sqlite", local_token=token, allowed_hosts={"testserver"})
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client:
                    self.assertEqual((await client.get("/")).status_code, 401)
                    page = await client.get("/", headers={"Authorization": "Bearer " + token})
                    self.assertEqual(page.status_code, 200)
                    self.assertIn("HttpOnly", page.headers["set-cookie"])
                    self.assertEqual((await client.get("/api/state")).status_code, 200)
                    self.assertEqual((await client.post("/api/market/refresh")).status_code, 403)
                    response = await client.post("/api/market/refresh", headers={"X-CSRF-Token": app.state.csrf})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["refreshed"], 0)
            finally:
                app.state.store.close()


if __name__ == "__main__":
    unittest.main()
