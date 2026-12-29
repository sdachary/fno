"""Deploy configuration consistency (KAN-203)."""

import pathlib
import unittest


class TestDeployConfig(unittest.TestCase):
    def test_worker_static_assets_config(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        wrangler = (root / "wrangler.toml").read_text()
        oracle_workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn('name = "fno-signals"', wrangler)
        self.assertIn('main = "worker.js"', wrangler)
        self.assertIn('[assets]', wrangler)
        self.assertIn('directory = "./web"', wrangler)
        self.assertIn('binding = "ASSETS"', wrangler)
        self.assertIn('pattern = "fno.vayalabs.in"', wrangler)
        self.assertIn('custom_domain = true', wrangler)
        self.assertNotIn("wrangler pages deploy", oracle_workflow)
        self.assertNotIn("CLOUDFLARE_API_TOKEN", oracle_workflow)
        self.assertNotIn("fno-market-status", wrangler + oracle_workflow)
        self.assertTrue((root / "web/index.html").exists())
        self.assertTrue((root / "worker.js").exists())

    def test_ci_is_stateless_and_oracle_backed(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertNotIn("actions/cache", workflow)
        for secret in ("ORACLE_USER", "ORACLE_PASSWORD", "ORACLE_DSN",
                       "ORACLE_WALLET_BASE64"):
            self.assertIn(secret, workflow)
        self.assertIn("python scripts/daily_job.py --fetch", workflow)
        self.assertIn("-r requirements.txt", workflow)

    def test_committed_fixture_keeps_ci_backtest_tests_running(self):
        import pickle
        root = pathlib.Path(__file__).resolve().parents[1]
        fixture = root / "tests/fixtures/backtest_sessions.pkl"
        self.assertTrue(fixture.exists())
        with fixture.open("rb") as f:
            data = pickle.load(f)
        self.assertGreaterEqual(len(data["bars"]), 260)
        self.assertTrue(data["sessions"])

    def test_ci_fails_on_excessive_skips(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn("skipped=", workflow)
        self.assertIn("exit 1", workflow)

    def test_schedule_is_a_single_daily_evidence_run(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn('cron: "15 10 * * 1-5"', workflow)
        self.assertNotIn('cron: "*/15', workflow)
        self.assertNotIn("Fetch index history", workflow)
        self.assertNotIn("200 days ago", workflow)

    def test_live_refresh_is_not_cdn_cached(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        headers = (root / "config/_headers").read_text()
        self.assertIn("/index.html", headers)
        self.assertIn("/signals.json", headers)
        self.assertEqual(headers.count("Cache-Control: no-store"), 2)

    def test_backfill_workflow_migrates_full_archive_from_ci(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/backfill-oracle.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("--kind fo", workflow)
        self.assertIn("--kind index", workflow)
        self.assertIn("scripts/seed_oracle.py", workflow)
        self.assertIn("ORACLE_WALLET_BASE64", workflow)

    def test_settlement_workflow_is_cloud_only(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/settle-paper.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("--kind fo", workflow)
        self.assertIn("--kind index", workflow)
        self.assertIn("build_backtest_cache.py --rebuild", workflow)
        self.assertIn("scripts/settle_paper.py --apply", workflow)
        self.assertIn("ORACLE_WALLET_BASE64", workflow)
        # Dispatch inputs go through env, never straight into a shell string.
        self.assertNotIn('"${{ inputs.', workflow)
        self.assertIn("FO_START: ${{ inputs.fo_start }}", workflow)

    def test_workflow_inputs_never_enter_shell_directly(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/backfill-oracle.yml").read_text()
        self.assertNotIn('"${{ inputs.', workflow)
        self.assertIn("date.fromisoformat", workflow)
        self.assertIn("FO_START: ${{ inputs.fo_start }}", workflow)

    def test_pages_function_proxy_exists(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        function = (root / "functions/api/live.js").read_text()
        self.assertIn("https://mcp.nseindia.in/cmmkt/mcp", function)
        self.assertIn("export async function onRequest", function)
        self.assertIn("'cache-control': 'no-store'", function)

    def test_ci_runs_the_pages_function_tests(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn(
            "node --test tests/test_live_function.mjs tests/test_visuals.mjs tests/test_frontend.mjs",
            workflow,
        )

    def test_daily_job_publishes_only_the_snapshot_to_the_pages_output(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn("contents: write", workflow)
        self.assertIn("cp public/signals.json web/signals.json", workflow)
        self.assertIn("git add web/signals.json", workflow)
        self.assertIn("git push origin HEAD:main", workflow)
        self.assertNotIn("cp public/index.html web/index.html", workflow)
        self.assertNotIn("CLOUDFLARE_API_TOKEN", workflow)
        self.assertIn(
            "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'",
            workflow,
        )

    def test_oracle_driver_is_pinned_in_every_workflow(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        self.assertIn("oracledb==26.2.0", (root / "requirements.txt").read_text())
        for name in ("fno.yml", "seed-oracle.yml", "backfill-oracle.yml"):
            text = (root / ".github/workflows" / name).read_text()
            self.assertIn("-r requirements.txt", text)
            self.assertNotIn("pip install --quiet oracledb", text)

    def test_security_posture_is_documented(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        doc = (root / "docs/SECURITY.md").read_text()
        self.assertIn("Cloudflare Access", doc)
        self.assertIn("fno_app", doc)
        self.assertIn("rotate", doc.lower())
        self.assertFalse((root / ".env").exists())
        self.assertFalse(any(root.glob("Wallet_*.zip")))

    def test_cycle_workflow_is_dispatch_only_and_oracle_backed(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/cycle.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("scripts/run_cycle_oracle.py", workflow)
        self.assertIn("ORACLE_WALLET_BASE64", workflow)
        self.assertNotIn("actions/cache", workflow)

    def test_gonogo_workflow_is_dispatch_only_and_stateless(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/gonogo.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertIn("scripts/run_gonogo.py", workflow)
        self.assertIn("--kind fo", workflow)
        self.assertIn("--kind index", workflow)
        self.assertNotIn("actions/cache", workflow)

    def test_oracle_seed_workflow_is_dispatch_only_and_secret_gated(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/seed-oracle.yml").read_text()
        self.assertIn("workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertNotIn("push:", workflow)
        for secret in ("ORACLE_USER", "ORACLE_PASSWORD", "ORACLE_DSN",
                       "ORACLE_WALLET_BASE64"):
            self.assertIn(secret, workflow)
        self.assertIn("scripts/seed_oracle.py", workflow)

    def test_ci_python_matches_project_floor(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        workflow = (root / ".github/workflows/fno.yml").read_text()
        self.assertIn('python-version: "3.12"', workflow)
        self.assertNotIn('python-version: "3.11"', workflow)


if __name__ == "__main__":
    unittest.main()
