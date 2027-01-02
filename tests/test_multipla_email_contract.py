"""Contratto BOOK -> HTML SAFE/QUOTA. Solo Python standard, rete esclusa."""
from contextlib import redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import random
import socket
import textwrap
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request


WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/tennis-multipla-email.yml"


def row(key="A", n=30, wins=30, net=36.0, avg=2.2, low=0.8865):
    return {"config_id": key, "threshold": 0.45, "label": "Config " + key,
            "stats": {"n": n, "wins": wins, "losses": n - wins, "net_units": net,
                      "wilson_low": low, "win_rate": round(wins / n, 4) if n else None,
                      "avg_odds": avg, "roi": round(net / n, 4) if n else None}}


def render(rows, fail=False):
    source = WORKFLOW.read_text(encoding="utf-8").split("python3 - <<'PY'\n", 1)[1]
    source = textwrap.dedent(source).split("\nPY\n", 1)[0]
    data = {"multipla": {"table": rows}, "marker": "PRIVATE_BACKEND_FIXTURE"}
    result = BytesIO()
    result.status = 202
    if fail:
        result = urllib.error.HTTPError("offline", 422, "rejected", {},
                                       BytesIO(b"PRIVATE_RESPONSE_BODY"))
    replies = [BytesIO(json.dumps(data).encode()), result]
    scope, log = {}, StringIO()
    with patch.dict(os.environ, {"OPS_CRON_TOKEN": "dummy-only", "RESEND_API_KEY": "dummy-only"},
                    clear=True), patch.object(socket.socket, "connect", side_effect=AssertionError), \
         patch.object(urllib.request, "urlopen", side_effect=replies) as request, \
         redirect_stdout(log), redirect_stderr(log):
        try:
            exec(compile(source, str(WORKFLOW), "exec"), scope)
        except SystemExit as exc:
            if not fail or exc.code != 1:
                raise
        else:
            if fail:
                raise AssertionError("Errore di invio simulato ignorato")
    if request.call_count != 2:
        raise AssertionError("Richieste simulate inattese")
    body = json.loads(request.call_args_list[1].args[0].data)["html"]
    return body, [r.get("config_id") for r in scope["safe"]], [
        r.get("config_id") for r in scope["quota"]], log.getvalue()


class TestBookEmail(unittest.TestCase):
    def test_book_grid(self):
        key = "mkt:L2-F-1.25-1.55-tutte@45"
        valid = row(key)
        valid["label"] = "Config <A>"
        rows = [row(str(i), 0, 0, 0) for i in range(143)] + [valid]
        shuffled = rows[:]
        random.Random(11).shuffle(shuffled)
        for ordered in (rows, rows[::-1], shuffled):
            body, safe, quota, _ = render(ordered)
            self.assertEqual((safe, quota), ([key], [key]))
            for fragment in ("STORICO AGGREGATO", "Config &lt;A&gt;", "chiuse 30",
                             "Unità nette +36.00", "ROI +120.00%", "88.65%"):
                self.assertEqual(body.count(fragment), 2)
            self.assertNotIn("IN ATTESA", body)

    def test_model_and_market_ids(self):
        key = "L3-S-1.30-1.60-solo_valore-s1.55-1.85@55"
        valid = [key, "mkt:" + key]
        _, safe, quota, _ = render([row(k) for k in reversed(valid)])
        self.assertEqual((safe, quota), (valid, valid))
        for bad in ("<A>", "mkt:", "mkt:mkt:A", "bad:A", "A:B", "A B", "", None):
            with self.subTest(bad=bad):
                item = row()
                item["config_id"] = bad
                self.assertEqual(render([item])[1:3], ([], []))

    def test_non_finite_win_rate(self):
        for key in ("win_rate", "hit_rate", "win_pct", "win_percentage"):
            for value in (float("nan"), float("inf"), -float("inf")):
                with self.subTest(key=key, value=value):
                    item = row()
                    item["stats"][key] = value
                    self.assertEqual(render([item])[1:3], ([], []))

    def test_minimum_and_empty(self):
        for rows in ([], [row(n=0, wins=0, net=0)], [row(n=29, wins=29, net=34.8)]):
            body, safe, quota, _ = render(rows)
            self.assertEqual((safe, quota), ([], []))
            self.assertEqual(body.count("NOT_EVALUABLE"), 2)
            self.assertNotIn("STORICO AGGREGATO", body)

    def test_small_negative_and_rounded_roi(self):
        for net, expected in ((-0.15, "-0.50%"), (0.15, "+0.50%"), (1, "+3.33%"), (0, "+0.00%")):
            item = row(wins=15, net=net, low=0.3315)
            self.assertEqual(render([item])[0].count("ROI " + expected), 2)

    def test_reject_preconverted_roi(self):
        item = row()
        item["stats"]["roi"] = 120
        self.assertEqual(render([item])[1:3], ([], []))

    def test_sentinel_or_missing_even_with_large_n(self):
        for sentinel in (None, -999, "-999", float("nan")):
            item = row(n=1000, wins=0, net=-1000, low=0)
            item["stats"]["roi"] = -0.999
            if sentinel is None:
                del item["stats"]["net_units"]
            else:
                item["stats"]["net_units"] = sentinel
            self.assertEqual(render([item])[1:3], ([], []))

    def test_invalid_stats_and_identity(self):
        for field, value in (("losses", 1), ("losses", False), ("losses", None), ("wins", -1), ("n", True),
                             ("avg_odds", 1), ("roi", -3), ("roi", 1.191), ("win_rate", 0.1),
                             ("wilson_low", float("inf"))):
            item = row()
            item["stats"][field] = value
            self.assertEqual(render([item])[1:3], ([], []))
        item = row()
        del item["config_id"]
        self.assertEqual(render([item])[1:3], ([], []))

    def test_ties_and_rankings(self):
        rows = [row("B"), row("A"), row("C"), row("D", wins=15, net=15, avg=3, low=0.3315)]
        for ordered in (rows, rows[::-1]):
            self.assertEqual(render(ordered)[1:3], (["A", "B", "C"], ["D", "A", "B"]))

    def test_logs(self):
        for fail in (True, False):
            log = render([row("PRIVATE_CONFIG")], fail)[3]
            for marker in ("PRIVATE_", "dummy-only", "net_units", "STORICO AGGREGATO"):
                self.assertNotIn(marker, log)


if __name__ == "__main__":
    unittest.main()
