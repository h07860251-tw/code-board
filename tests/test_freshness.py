"""精選兌換碼新鮮度與 scripts/check_freshness.py 的標準庫測試。"""

from __future__ import annotations

import contextlib
import copy
import datetime
import io
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import check_freshness  # noqa: E402
from server import featured_freshness  # noqa: E402

TZ8 = datetime.timezone(datetime.timedelta(hours=8))
UPDATED = datetime.datetime(2026, 12, 30, 21, 35, tzinfo=TZ8)


def make_data(**overrides: object) -> dict:
    data = {
        "updated_at": UPDATED.isoformat(),
        "updated_label": "2026/12/30 21:35（UTC+8）",
        "freshness": {"aging_hours": 24, "stale_hours": 72},
        "disclaimer": "測試資料，實際以官方為準。",
        "games": [
            {
                "id": "sample-game",
                "name": "範例遊戲",
                "rank": 5,
                "version": "1.2",
                "official_url": "https://example.com/",
                "source_url": "https://example.com/codes",
                "codes": [
                    {
                        "code": "NEWCODE",
                        "reward": "原石 ×30",
                        "expires_at": "2027-01-15T23:59:00+08:00",
                        "expiry_label": "至 2027/01/15",
                        "added_at": "2026-12-29T00:00:00+08:00",
                    }
                ],
            }
        ],
    }
    data.update(overrides)
    return data


class ServerFreshnessTests(unittest.TestCase):
    def test_status_thresholds(self) -> None:
        data = {"updated_at": UPDATED.isoformat(), "freshness": {"aging_hours": 24, "stale_hours": 72}}
        cases = (
            (UPDATED + datetime.timedelta(hours=2), "fresh", 2.0),
            (UPDATED + datetime.timedelta(hours=24), "aging", 24.0),
            (UPDATED + datetime.timedelta(hours=71, minutes=59), "aging", 71.98),
            (UPDATED + datetime.timedelta(hours=72), "stale", 72.0),
            (UPDATED - datetime.timedelta(hours=3), "fresh", 0.0),
        )
        for now, expected_status, expected_age in cases:
            with self.subTest(now=now.isoformat()):
                result = featured_freshness(data, now)
                self.assertEqual(result["status"], expected_status)
                self.assertAlmostEqual(result["age_hours"], expected_age, places=2)
                self.assertEqual(result["aging_hours"], 24)
                self.assertEqual(result["stale_hours"], 72)
                self.assertEqual(result["updated_at"], data["updated_at"])

    def test_unknown_when_timestamp_missing_or_invalid(self) -> None:
        for data in (
            {},
            {"updated_at": "not-a-date"},
            {"updated_at": "2026-12-30T21:35:00"},  # 沒有時區
            {"updated_at": 12345},
        ):
            with self.subTest(data=data):
                self.assertEqual(featured_freshness(data, UPDATED)["status"], "unknown")

    def test_thresholds_fall_back_to_safe_defaults(self) -> None:
        for config, aging, stale in (
            ({"aging_hours": 0, "stale_hours": 10}, 24, 72),
            ({"aging_hours": 12, "stale_hours": 6}, 12, 72),
            ({"aging_hours": True, "stale_hours": "x"}, 24, 72),
            ({"aging_hours": 30, "stale_hours": 10}, 30, 72),
        ):
            with self.subTest(config=config):
                result = featured_freshness({"updated_at": UPDATED.isoformat(), "freshness": config}, UPDATED)
                self.assertEqual(result["aging_hours"], aging)
                self.assertEqual(result["stale_hours"], stale)

    def test_future_timestamp_is_treated_as_fresh_not_negative(self) -> None:
        future = (UPDATED + datetime.timedelta(hours=5)).isoformat()
        result = featured_freshness({"updated_at": future}, UPDATED)
        self.assertEqual(result["status"], "fresh")
        self.assertEqual(result["age_hours"], 0.0)


class CheckFreshnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.real_data = json.loads(
            (ROOT / "static" / "data" / "featured-games.json").read_text(encoding="utf-8")
        )
        self.updated = datetime.datetime.fromisoformat(self.real_data["updated_at"])

    def test_real_file_is_valid_and_fresh(self) -> None:
        report = check_freshness.check_featured_data(
            self.real_data,
            self.updated + datetime.timedelta(hours=1),
            static_dir=ROOT / "static",
        )
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["summary"]["status"], "fresh")
        self.assertEqual(report["summary"]["games"], 5)
        self.assertEqual(report["summary"]["codes"], 18)
        self.assertEqual(report["summary"]["active_codes"], 18)
        self.assertEqual(report["summary"]["expired_codes"], 0)
        self.assertEqual(report["errors"], [])

    def test_aging_and_stale(self) -> None:
        aging = check_freshness.check_featured_data(
            self.real_data,
            self.updated + datetime.timedelta(hours=30),
            static_dir=ROOT / "static",
        )
        self.assertTrue(aging["ok"])
        self.assertEqual(aging["summary"]["status"], "aging")
        self.assertTrue(any("未超過" not in w and "小時未更新" in w for w in aging["warnings"]))

        stale = check_freshness.check_featured_data(
            self.real_data,
            self.updated + datetime.timedelta(hours=73),
            static_dir=ROOT / "static",
        )
        self.assertFalse(stale["ok"])
        self.assertEqual(stale["summary"]["status"], "stale")
        self.assertTrue(any("超過上限" in e for e in stale["errors"]))

    def test_expired_code_is_reported_but_not_an_error(self) -> None:
        data = make_data()
        report = check_freshness.check_featured_data(
            data,
            datetime.datetime(2027, 2, 1, tzinfo=TZ8),
            max_age_hours=99999,
            aging_hours=24,
            static_dir=ROOT / "static",
            check_assets=False,
        )
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["summary"]["active_codes"], 0)
        self.assertEqual(report["summary"]["expired_codes"], 1)
        self.assertTrue(any("已於" in w and "到期" in w for w in report["warnings"]))

    def test_missing_asset_and_structural_errors(self) -> None:
        report = check_freshness.check_featured_data(
            make_data(),
            UPDATED,
            static_dir=ROOT / "static",
        )
        self.assertFalse(report["ok"])
        self.assertTrue(any("找不到主視覺" in e for e in report["errors"]))

        data = make_data()
        data["games"][0]["rank"] = 0
        data["games"][0]["codes"].append(copy.deepcopy(data["games"][0]["codes"][0]))
        data["games"][0]["codes"][1]["expires_at"] = "2027-01-15"
        report = check_freshness.check_featured_data(
            data,
            UPDATED,
            static_dir=ROOT / "static",
            check_assets=False,
        )
        self.assertFalse(report["ok"])
        joined = "\n".join(report["errors"])
        self.assertIn("rank", joined)
        self.assertIn("重複", joined)
        self.assertIn("expires_at", joined)

    def test_duplicate_game_id_and_missing_fields(self) -> None:
        data = make_data()
        clone = copy.deepcopy(data["games"][0])
        clone["codes"][0]["code"] = "OTHERCODE"
        data["games"].append(clone)
        del data["games"][0]["version"]
        del data["games"][0]["official_url"]
        del data["updated_label"]
        data["freshness"] = {"aging_hours": 24, "stale_hours": 72}
        report = check_freshness.check_featured_data(
            data,
            UPDATED,
            static_dir=ROOT / "static",
            check_assets=False,
        )
        self.assertFalse(report["ok"])
        joined = "\n".join(report["errors"])
        self.assertIn("id 重複", joined)
        self.assertIn("version", joined)
        self.assertIn("official_url", joined)
        self.assertIn("updated_label", joined)

    def test_invalid_updated_at_and_non_object(self) -> None:
        for data in (make_data(updated_at="2026-12-30 21:35"), make_data(games=[]), []):
            with self.subTest(data_type=type(data).__name__):
                report = check_freshness.check_featured_data(
                    data,
                    UPDATED,
                    static_dir=ROOT / "static",
                    check_assets=False,
                )
                self.assertFalse(report["ok"])

    def test_cli_exit_codes_and_json_output(self) -> None:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = check_freshness.main(
                [
                    "--now",
                    (self.updated + datetime.timedelta(hours=1)).isoformat(),
                    "--json",
                ]
            )
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["summary"]["status"], "fresh")

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = check_freshness.main(["--now", (self.updated + datetime.timedelta(hours=80)).isoformat()])
        self.assertEqual(code, 1)
        self.assertIn("[FAIL]", buffer.getvalue())

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check_freshness.main(["--now", "bad-time"]), 2)
            self.assertEqual(check_freshness.main(["--file", str(ROOT / "no-such-file.json")]), 2)
            self.assertEqual(check_freshness.main(["--max-age-hours", "0"]), 2)


if __name__ == "__main__":
    unittest.main()
