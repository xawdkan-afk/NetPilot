"""Full-range report aggregates from a disposable fixture database."""
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from test_phase4 import create_app, fixture


class ReportsTest(unittest.TestCase):
    def test_full_window_and_missing_observations(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = create_app(directory, endpoint=directory/'unused')
        c = self.enterContext(TestClient(app, base_url="http://localhost"))
        db = app.state.service.store
        start = "2026-05-05T00:00:00.000+00:00"
        end = "2026-05-05T01:00:00.000+00:00"
        cases = [("healthy", 0, 0), ("degraded", 260, 40), ("down", None, 100),
                 ("unknown", None, None), ("healthy", 9999, 0)]
        for n, (state, rtt, loss) in enumerate(cases, 1):
            frame = fixture(n)
            at = end if n == 5 else start
            frame["event"].update(timestamp=at, outcome="held")
            for wan, sample in frame["record"]["wans"].items():
                sample.update(started_at=at, completed_at=at)
                if wan == "primary":
                    sample.update(state=state)
                    sample["icmp"].update(mean_rtt_ms=rtt, loss_percent=loss)
            db.ingest(frame)
        params = dict(start="2026-05-05T05:00:00+05:00", end=end)
        report = c.get("/api/reports", params=params).json()
        w = report["wans"]["primary"]
        self.assertEqual(w["samples"], 4)
        self.assertEqual([w[k] for k in ("healthy", "degraded", "down", "unknown")], [1]*4)
        self.assertEqual((w["min_rtt_ms"], w["mean_rtt_ms"], w["max_rtt_ms"]), (0, 130, 260))
        self.assertEqual((w["missing_rtt"], w["missing_loss"]), (2, 1))
        self.assertAlmostEqual(w["mean_loss_percent"], 140/3)
        self.assertEqual(w["first_at"], w["last_at"])
        self.assertIsNone(report["wans"]["backup"]["min_rtt_ms"])
        self.assertEqual(report["event_count"], len(c.get("/api/events", params=params).json()["items"]))
        self.assertEqual(c.get("/api/reports", params=dict(start="2026-05-04T23:00:00Z", end=start)).json()["wans"], {})
