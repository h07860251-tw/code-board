"""API 與核心流程的標準庫測試：python -m unittest discover -s tests -v"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server import (  # noqa: E402
    DEFAULT_INVITE_EVENT_KEY,
    INVITE_EVENTS,
    Store,
    create_server,
)

BASE_INVITE_EVENT = dict(INVITE_EVENTS[DEFAULT_INVITE_EVENT_KEY])


def encode_tokens(mapping: dict[str, str]) -> str:
    return urllib.parse.quote(json.dumps(mapping, separators=(",", ":")))


class ServerTestCase(unittest.TestCase):
    claim_ttl = 600
    invite_event: dict[str, Any] | None = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        db_path = Path(cls._tmp.name) / "test.db"
        cls.server = create_server(
            "127.0.0.1",
            0,
            db_path,
            claim_ttl=cls.claim_ttl,
            quiet=True,
            invite_event=cls.invite_event,
        )
        cls.port = cls.server.server_address[1]
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(
            target=cls.server.serve_forever,
            kwargs={"poll_interval": 0.03},
            daemon=True,
        )
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls._tmp.cleanup()

    # -- helpers -----------------------------------------------------------

    def unique_code(self) -> str:
        raw = secrets.token_hex(4).upper()
        return f"T-{raw[:4]}-{raw[4:]}"

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
    ) -> tuple[int, Any]:
        data: bytes | None = None
        request_headers = dict(headers or {})
        if raw_body is not None:
            data = raw_body
            request_headers.setdefault("Content-Type", "application/json")
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = urllib.request.Request(
            self.base + path, data=data, method=method, headers=request_headers
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw.decode("utf-8")) if raw else None

    def create(
        self,
        *,
        game: str = "鳴潮",
        code: str | None = None,
        kind: str = "single",
        note: str = "限定亞服",
        category: str | None = None,
        source: str | None = None,
        claim_tokens: dict[str, str] | None = None,
        owner_tokens: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        headers: dict[str, str] = {}
        if claim_tokens:
            headers["X-Claim-Tokens"] = encode_tokens(claim_tokens)
        if owner_tokens:
            headers["X-Owner-Tokens"] = encode_tokens(owner_tokens)
        body: dict[str, Any] = {
            "game": game,
            "code": code or self.unique_code(),
            "kind": kind,
            "note": note,
        }
        if category is not None:
            body["category"] = category
        if source is not None:
            body["source"] = source
        return self.request("POST", "/api/codes", body=body, headers=headers)

    def list_codes(
        self,
        *,
        claim_tokens: dict[str, str] | None = None,
        owner_tokens: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        headers: dict[str, str] = {}
        if claim_tokens:
            headers["X-Claim-Tokens"] = encode_tokens(claim_tokens)
        if owner_tokens:
            headers["X-Owner-Tokens"] = encode_tokens(owner_tokens)
        return self.request("GET", "/api/codes", headers=headers)

    def claim(
        self,
        code_id: str,
        *,
        claim_tokens: dict[str, str] | None = None,
        owner_tokens: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        headers: dict[str, str] = {}
        if claim_tokens:
            headers["X-Claim-Tokens"] = encode_tokens(claim_tokens)
        if owner_tokens:
            headers["X-Owner-Tokens"] = encode_tokens(owner_tokens)
        return self.request("POST", f"/api/codes/{code_id}/claim", body={}, headers=headers)

    def action(
        self,
        code_id: str,
        action: str,
        token: str | None = None,
        *,
        claim_tokens: dict[str, str] | None = None,
        owner_tokens: dict[str, str] | None = None,
    ) -> tuple[int, Any]:
        headers: dict[str, str] = {}
        if claim_tokens:
            headers["X-Claim-Tokens"] = encode_tokens(claim_tokens)
        if owner_tokens:
            headers["X-Owner-Tokens"] = encode_tokens(owner_tokens)
        body = {} if token is None else {"claim_token": token}
        return self.request("POST", f"/api/codes/{code_id}/{action}", body=body, headers=headers)

    def delete(self, code_id: str, owner_token: str | None) -> tuple[int, Any]:
        headers = {"X-Owner-Token": owner_token} if owner_token else {}
        return self.request("DELETE", f"/api/codes/{code_id}", headers=headers)

    def find(self, response: dict[str, Any], code_id: str) -> dict[str, Any] | None:
        for card in response["codes"]:
            if card["id"] == code_id:
                return card
        return None


class StaticAndValidationTests(ServerTestCase):
    def test_static_files_and_security_headers(self) -> None:
        for path, content_type in (
            ("/", "text/html"),
            ("/styles.css", "text/css"),
            ("/app.js", "text/javascript"),
            ("/favicon.svg", "image/svg+xml"),
            ("/data/featured-games.json", "application/json"),
            ("/assets/games/silver-palace.webp", "image/webp"),
            ("/assets/games/wuwa.webp", "image/webp"),
            ("/assets/games/tos.webp", "image/webp"),
            ("/assets/games/brown-dust-2.webp", "image/webp"),
            ("/assets/games/genshin.webp", "image/webp"),
            ("/assets/games/azur-promilia.webp", "image/webp"),
            ("/invite", "text/html"),
            ("/invite.css", "text/css"),
            ("/invite.js", "text/javascript"),
        ):
            with self.subTest(path=path):
                with urllib.request.urlopen(self.base + path, timeout=10) as response:
                    self.assertEqual(response.status, 200)
                    self.assertIn(content_type, response.headers["Content-Type"])
                    self.assertIn("default-src 'self'", response.headers["Content-Security-Policy"])
                    self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
                    self.assertEqual(response.headers["X-Frame-Options"], "DENY")
                    self.assertTrue(response.read())

    def test_featured_games_data_is_consistent(self) -> None:
        with urllib.request.urlopen(self.base + "/data/featured-games.json", timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))

        games = data["games"]
        self.assertEqual([game["name"] for game in games], ["白銀之城", "鳴潮", "神魔之塔", "棕色塵埃2", "原神"])
        self.assertEqual([game["rank"] for game in games], [6, 7, 9, 10, 18])
        self.assertTrue(all(1 <= game["rank"] <= 20 for game in games))
        self.assertTrue(all(game["version"] for game in games))
        self.assertTrue(data["updated_label"])
        self.assertTrue(data["disclaimer"])
        updated_at = datetime.datetime.fromisoformat(data["updated_at"])
        self.assertIsNotNone(updated_at.tzinfo)
        self.assertIsInstance(data["freshness"]["aging_hours"], int)
        self.assertIsInstance(data["freshness"]["stale_hours"], int)
        self.assertGreater(data["freshness"]["stale_hours"], data["freshness"]["aging_hours"])
        self.assertEqual(
            [game["name"] for game in games if game.get("redeem")],
            ["白銀之城", "棕色塵埃2", "原神"],
        )

        seen_codes: set[str] = set()
        for game in games:
            with self.subTest(game=game["name"]):
                self.assertRegex(game["id"], r"^[a-z0-9-]+$")
                self.assertTrue(game["codes"], "每個精選遊戲至少要有一組兌換碼")
                self.assertTrue(game["official_url"].startswith("https://"))
                self.assertTrue(game["source_url"].startswith("https://"))
                redeem = game.get("redeem")
                if redeem is not None:
                    self.assertTrue(redeem["url"].startswith("https://"))
                    self.assertEqual(redeem["label"], "官網兌換")
                    self.assertTrue(redeem["note"])
                    if "code_param" in redeem:
                        self.assertEqual(redeem["code_param"], "code")
                asset = f"/assets/games/{game['id']}.webp"
                with urllib.request.urlopen(self.base + asset, timeout=10) as response:
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.headers["Content-Type"], "image/webp")
                    self.assertIn("public, max-age=86400", response.headers["Cache-Control"])

                for code in game["codes"]:
                    self.assertNotIn(code["code"], seen_codes)
                    seen_codes.add(code["code"])
                    self.assertTrue(code["reward"] and code["expiry_label"])
                    if code["expires_at"] is not None:
                        expiry = datetime.datetime.fromisoformat(code["expires_at"])
                        self.assertIsNotNone(expiry.tzinfo)
                    if code.get("added_at") is not None:
                        added = datetime.datetime.fromisoformat(code["added_at"])
                        self.assertIsNotNone(added.tzinfo)

    def test_featured_api_reports_freshness(self) -> None:
        with urllib.request.urlopen(self.base + "/api/featured", timeout=10) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            payload = json.loads(response.read().decode("utf-8"))

        self.assertIn("games", payload)
        self.assertEqual(len(payload["games"]), 5)
        self.assertIsInstance(payload["server_now"], int)
        freshness = payload["freshness"]
        self.assertIn(freshness["status"], ("fresh", "aging", "stale"))
        self.assertIn("age_hours", freshness)
        self.assertIn("updated_at", freshness)
        self.assertGreater(freshness["aging_hours"], 0)
        self.assertGreaterEqual(freshness["stale_hours"], freshness["aging_hours"])
        self.assertEqual(freshness["status"], "fresh")

        status, body = self.request("POST", "/api/featured", body={})
        self.assertEqual(status, 405)
        self.assertIn("error", body)

    def test_unknown_routes_are_json_or_404(self) -> None:
        status, payload = self.request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertIn("error", payload)

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/missing-page", timeout=10)
        self.assertEqual(ctx.exception.code, 404)

    def test_validation_errors(self) -> None:
        cases = [
            ({"game": "", "code": "ABC-123", "kind": "single"}, "遊戲名稱"),
            ({"game": "鳴潮", "code": "   ", "kind": "single"}, "序號"),
            ({"game": "鳴潮", "code": "---", "kind": "single"}, "序號"),
            ({"game": "鳴潮", "code": "ABC-123", "kind": "lifetime"}, "使用方式"),
            ({"game": "鳴潮", "code": "ABC-123", "kind": "single", "note": "x" * 201}, "備註"),
            ({"game": "x" * 41, "code": "ABC-123", "kind": "single"}, "遊戲名稱"),
            ({"game": "鳴潮", "code": "A" * 121, "kind": "single"}, "序號"),
            ({"game": "鳴\n潮", "code": "ABC-123", "kind": "single"}, "遊戲名稱"),
            ({"game": "鳴潮", "code": "AB\nC", "kind": "single"}, "序號"),
        ]
        for body, message_part in cases:
            with self.subTest(body=body):
                status, payload = self.request("POST", "/api/codes", body=body)
                self.assertEqual(status, 400)
                self.assertIn(message_part, payload["error"])

    def test_invalid_json_and_wrong_content_type(self) -> None:
        status, payload = self.request("POST", "/api/codes", raw_body=b"{not json")
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

        request = urllib.request.Request(
            self.base + "/api/codes",
            data=b"game=x&code=y",
            method="POST",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 415)

    def test_malformed_token_header(self) -> None:
        status, payload = self.request(
            "GET", "/api/codes", headers={"X-Claim-Tokens": "not-json"}
        )
        self.assertEqual(status, 400)
        self.assertIn("error", payload)

    def test_game_aliases_are_grouped(self) -> None:
        aliases = [
            ("星芎鐵道", "崩壞：星穹鐵道"),
            ("星鐵", "崩壞：星穹鐵道"),
            ("崩壞星穹鐵道", "崩壞：星穹鐵道"),
            ("終末地", "明日方舟：終末地"),
            ("明日方舟終末地", "明日方舟：終末地"),
            ("鳴潮", "鳴潮"),
            ("Wuthering Waves", "鳴潮"),
            ("絕區零", "絕區零"),
            ("我的自訂遊戲", "我的自訂遊戲"),
        ]
        for entered, expected in aliases:
            with self.subTest(entered=entered):
                status, payload = self.create(game=entered)
                self.assertEqual(status, 201, payload)
                self.assertEqual(payload["code"]["game"], expected)


class SingleUseFlowTests(ServerTestCase):
    def test_single_code_lifecycle(self) -> None:
        code = self.unique_code()
        status, created = self.create(code=f"  {code}  ", note="限定亞服\n到期日 12/31")
        self.assertEqual(status, 201, created)
        card = created["code"]
        code_id = card["id"]
        self.assertRegex(code_id, r"^[0-9a-f]{12}$")
        self.assertEqual(card["status"], "available")
        self.assertEqual(card["kind"], "single")
        self.assertIsNone(card["code"], "未領取的一次性序號不應外洩")
        self.assertTrue(card["owned_by_me"])
        self.assertIsNone(card["claim_expires_at"])
        self.assertIsNone(card["remaining_seconds"])
        owner_token = created["owner_token"]
        self.assertTrue(owner_token)

        # 列表：未領取時對任何人都隱藏序號，但分享者看得到自己的擁有權。
        status, listing = self.list_codes(owner_tokens={code_id: owner_token})
        self.assertEqual(status, 200)
        found = self.find(listing, code_id)
        assert found is not None
        self.assertIsNone(found["code"])
        self.assertTrue(found["owned_by_me"])
        self.assertFalse(found["claimed_by_me"])

        # 第一個人領取：拿到明文序號與憑證。
        status, claimed = self.claim(code_id)
        self.assertEqual(status, 200, claimed)
        first_token = claimed["claim_token"]
        self.assertTrue(first_token)
        self.assertEqual(claimed["code"]["status"], "claimed")
        self.assertEqual(claimed["code"]["code"], code)
        self.assertTrue(claimed["code"]["claimed_by_me"])
        self.assertEqual(claimed["code"]["remaining_seconds"], 600)

        # 第二個人想領取：被拒絕，且看不到序號。
        status, second = self.claim(code_id)
        self.assertEqual(status, 409)
        self.assertIn("手腳慢了一步", second["error"])

        # 別人看列表：只看到「使用中」，沒有序號；領取者自己則看得到。
        status, other_list = self.list_codes()
        other_view = self.find(other_list, code_id)
        assert other_view is not None
        self.assertEqual(other_view["status"], "claimed")
        self.assertIsNone(other_view["code"])
        self.assertFalse(other_view["claimed_by_me"])
        self.assertEqual(other_view["claim_expires_at"], claimed["code"]["claim_expires_at"])

        status, mine_list = self.list_codes(claim_tokens={code_id: first_token})
        mine_view = self.find(mine_list, code_id)
        assert mine_view is not None
        self.assertEqual(mine_view["code"], code)
        self.assertTrue(mine_view["claimed_by_me"])

        # 別人亂拿憑證：不能放回、也不能標記已使用。
        status, wrong_release = self.action(code_id, "release", "wrong-token")
        self.assertEqual(status, 409)
        status, wrong_use = self.action(code_id, "use", "wrong-token")
        self.assertEqual(status, 409)
        status, empty_use = self.action(code_id, "use")
        self.assertEqual(status, 409)
        _, checked_list = self.list_codes()
        self.assertEqual(self.find(checked_list, code_id)["status"], "claimed")
        self.assertIsNone(self.find(checked_list, code_id)["code"])

        # 領取者標記已使用：序號立刻從回應與資料庫消失。
        status, used = self.action(code_id, "use", first_token)
        self.assertEqual(status, 200, used)
        self.assertEqual(used["code"]["status"], "used")
        self.assertIsNone(used["code"]["code"])
        self.assertIsNotNone(used["code"]["used_at"])

        status, listing = self.list_codes(claim_tokens={code_id: first_token})
        used_view = self.find(listing, code_id)
        assert used_view is not None
        self.assertEqual(used_view["status"], "used")
        self.assertIsNone(used_view["code"])
        self.assertFalse(used_view["claimed_by_me"])
        self.assertIsNone(used_view["claim_expires_at"])

        # 重複標記已使用：幂等成功。
        status, again = self.action(code_id, "use", first_token)
        self.assertEqual(status, 200)
        self.assertEqual(again["code"]["status"], "used")

        # 已使用的序號不能再領取、放回，也不能重複張貼（忽略大小寫與連字號）。
        status, late_claim = self.claim(code_id)
        self.assertEqual(status, 409)
        status, late_release = self.action(code_id, "release", first_token)
        self.assertEqual(status, 409)
        duplicate_variant = code.lower().replace("-", " ")
        status, duplicate = self.create(code=duplicate_variant)
        self.assertEqual(status, 409)
        self.assertIn("已被使用", duplicate["error"])

        # 原始分享者可以刪除；其他人不行。
        status, payload = self.delete(code_id, "not-the-owner")
        self.assertEqual(status, 403)
        status, payload = self.delete(code_id, None)
        self.assertEqual(status, 403)
        status, payload = self.delete(code_id, owner_token)
        self.assertEqual(status, 200, payload)
        status, listing = self.list_codes()
        self.assertIsNone(self.find(listing, code_id))

    def test_duplicate_available_code_is_rejected(self) -> None:
        code = self.unique_code()
        status, first = self.create(code=code)
        self.assertEqual(status, 201)
        status, second = self.create(code=f" {code.lower()} ", game="原神")
        self.assertEqual(status, 409)
        self.assertIn("已經在清單上", second["error"])
        # 名單上仍然只有一筆原始資料。
        _, listing = self.list_codes()
        matches = [c for c in listing["codes"] if c["id"] == first["code"]["id"]]
        self.assertEqual(len(matches), 1)

    def test_direct_mark_used_from_available(self) -> None:
        code = self.unique_code()
        status, created = self.create(code=code)
        code_id = created["code"]["id"]
        status, payload = self.action(code_id, "use")
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["code"]["status"], "used")
        self.assertIsNone(payload["code"]["code"])
        _, listing = self.list_codes()
        view = self.find(listing, code_id)
        self.assertEqual(view["status"], "used")
        self.assertIsNone(view["code"])

    def test_release_returns_code_to_available(self) -> None:
        code = self.unique_code()
        status, created = self.create(code=code)
        code_id = created["code"]["id"]

        status, claimed = self.claim(code_id)
        token_a = claimed["claim_token"]

        # 尚未到期，另一個人不能搶走，也不能直接用 claim 覆蓋。
        status, blocked = self.claim(code_id)
        self.assertEqual(status, 409)

        status, released = self.action(code_id, "release", token_a)
        self.assertEqual(status, 200, released)
        self.assertEqual(released["code"]["status"], "available")
        self.assertIsNone(released["code"]["code"])
        self.assertIsNone(released["code"]["claim_expires_at"])

        # 重複放回是幂等的。
        status, released_again = self.action(code_id, "release", token_a)
        self.assertEqual(status, 200)
        self.assertEqual(released_again["code"]["status"], "available")

        # 另一個人重新領取後，舊憑證不能再操作。
        status, reclaimed = self.claim(code_id)
        self.assertEqual(status, 200, reclaimed)
        token_b = reclaimed["claim_token"]
        self.assertNotEqual(token_a, token_b)
        self.assertEqual(reclaimed["code"]["code"], code)

        status, stale = self.action(code_id, "release", token_a)
        self.assertEqual(status, 409)
        status, stale = self.action(code_id, "use", token_a)
        self.assertEqual(status, 409)

        status, used = self.action(code_id, "use", token_b)
        self.assertEqual(status, 200, used)
        self.assertEqual(used["code"]["status"], "used")

    def test_unknown_code_id(self) -> None:
        missing = "0" * 12
        status, payload = self.claim(missing)
        self.assertEqual(status, 404)
        status, payload = self.action(missing, "use")
        self.assertEqual(status, 404)
        status, payload = self.delete(missing, "token")
        self.assertEqual(status, 404)


class MultiUseFlowTests(ServerTestCase):
    def test_multi_use_code_is_visible_and_needs_no_claim(self) -> None:
        code = self.unique_code()
        status, created = self.create(code=code, kind="multi", note="週末限定")
        self.assertEqual(status, 201, created)
        card = created["code"]
        code_id = card["id"]
        self.assertEqual(card["kind"], "multi")
        self.assertEqual(card["status"], "available")
        self.assertEqual(card["code"], code)
        self.assertIsNone(card["claim_expires_at"])

        # 列表對所有人都直接顯示序號。
        _, listing = self.list_codes()
        view = self.find(listing, code_id)
        assert view is not None
        self.assertEqual(view["code"], code)
        self.assertEqual(view["status"], "available")

        # 多人可用的序號不進領取流程，也不會被標記已使用。
        status, payload = self.claim(code_id)
        self.assertEqual(status, 400)
        status, payload = self.action(code_id, "use")
        self.assertEqual(status, 400)
        status, payload = self.action(code_id, "release", "token")
        self.assertEqual(status, 400)

        # 狀態始終可用；擁有者可以刪除。
        _, listing = self.list_codes()
        self.assertEqual(self.find(listing, code_id)["status"], "available")
        status, payload = self.delete(code_id, created["owner_token"])
        self.assertEqual(status, 200, payload)
        _, listing = self.list_codes()
        self.assertIsNone(self.find(listing, code_id))

    def test_multi_and_single_share_duplicate_detection(self) -> None:
        code = self.unique_code()
        status, _ = self.create(code=code, kind="single")
        self.assertEqual(status, 201)
        status, payload = self.create(code=code.replace("-", ""), kind="multi")
        self.assertEqual(status, 409)
        self.assertIn("error", payload)


class CodeCategoryTests(ServerTestCase):
    def test_category_defaults_and_drink_source_lifecycle(self) -> None:
        # 未帶 category 的舊前端或 API 呼叫，一律視為一般序號。
        status, created = self.create(code=self.unique_code())
        self.assertEqual(status, 201, created)
        legacy_card = created["code"]
        self.assertEqual(legacy_card["category"], "standard")
        self.assertEqual(legacy_card["source"], "")

        # 一般序號即使誤送來源也會被忽略，避免儲存不相關的品牌文字。
        status, created = self.create(
            code=self.unique_code(), category="standard", source="不應保存的品牌"
        )
        self.assertEqual(status, 201, created)
        self.assertEqual(created["code"]["category"], "standard")
        self.assertEqual(created["code"]["source"], "")

        # 飲料合作序號：保留品牌來源，仍走一次性序號的遮罩與保留流程。
        code = self.unique_code()
        status, created = self.create(
            code=code,
            category="drink",
            source="  泰山冰鎮　×　神魔之塔  ",
            note="瓶蓋序號",
        )
        self.assertEqual(status, 201, created)
        card = created["code"]
        code_id = card["id"]
        self.assertEqual(card["category"], "drink")
        self.assertEqual(card["source"], "泰山冰鎮 × 神魔之塔")
        self.assertEqual(card["kind"], "single")
        self.assertIsNone(card["code"], "未領取的飲料合作一次性序號也要遮罩")

        status, listing = self.list_codes()
        self.assertEqual(status, 200)
        view = self.find(listing, code_id)
        assert view is not None
        self.assertEqual(view["category"], "drink")
        self.assertEqual(view["source"], "泰山冰鎮 × 神魔之塔")
        self.assertIsNone(view["code"])

        status, claimed = self.claim(code_id)
        self.assertEqual(status, 200, claimed)
        self.assertEqual(claimed["code"]["category"], "drink")
        self.assertEqual(claimed["code"]["source"], "泰山冰鎮 × 神魔之塔")
        self.assertEqual(claimed["code"]["code"], code)

        # 使用後明文清空，但類型與品牌標示仍留在已使用紀錄。
        status, used = self.action(code_id, "use", claimed["claim_token"])
        self.assertEqual(status, 200, used)
        self.assertEqual(used["code"]["status"], "used")
        self.assertEqual(used["code"]["category"], "drink")
        self.assertEqual(used["code"]["source"], "泰山冰鎮 × 神魔之塔")
        self.assertIsNone(used["code"]["code"])

        # 其他來源類型（通路合作、實體活動）也能保存。
        for category, source in (
            ("retail", "7-ELEVEN 滿額贈"),
            ("event", "巴哈站聚 2026"),
        ):
            with self.subTest(category=category):
                status, created = self.create(
                    code=self.unique_code(), category=category, source=source
                )
                self.assertEqual(status, 201, created)
                self.assertEqual(created["code"]["category"], category)
                self.assertEqual(created["code"]["source"], source)

        # 多人可用的飲料合作碼：不遮罩、不進領取流程，但保留類型與品牌。
        status, created = self.create(
            code=self.unique_code(),
            kind="multi",
            category="drink",
            source="7-ELEVEN 杯套",
        )
        self.assertEqual(status, 201, created)
        multi_card = created["code"]
        self.assertEqual(multi_card["category"], "drink")
        self.assertEqual(multi_card["source"], "7-ELEVEN 杯套")
        self.assertIsNotNone(multi_card["code"])
        status, blocked = self.claim(multi_card["id"])
        self.assertEqual(status, 400)

    def test_category_and_source_validation(self) -> None:
        cases = [
            ({"category": "coffee"}, "序號類型"),
            ({"category": 123}, "序號類型"),
            ({"category": ["drink"]}, "序號類型"),
            ({"category": True}, "序號類型"),
            ({"category": "drink", "source": 123}, "來源"),
            ({"category": "drink", "source": ["泰山"]}, "來源"),
            ({"category": "drink", "source": "x" * 41}, "最多 40"),
            ({"category": "retail", "source": "x" * 41}, "最多 40"),
            ({"category": "event", "source": "巴哈\n站聚"}, "換行"),
            ({"category": "drink", "source": "泰山\x07冰鎮"}, "控制"),
        ]
        for extra, message_part in cases:
            with self.subTest(extra=extra):
                body = {"game": "鳴潮", "code": self.unique_code(), "kind": "single", **extra}
                status, payload = self.request("POST", "/api/codes", body=body)
                self.assertEqual(status, 400, payload)
                self.assertIn(message_part, payload["error"])

        # 空字串或 null 的 category 視為一般序號；typed 類型可省略來源。
        for extra, expected_category in (
            ({"category": ""}, "standard"),
            ({"category": None}, "standard"),
            ({"category": "drink"}, "drink"),
            ({"category": "drink", "source": None}, "drink"),
            ({"category": "event", "source": "   "}, "event"),
        ):
            with self.subTest(extra=extra):
                body = {"game": "鳴潮", "code": self.unique_code(), "kind": "single", **extra}
                status, payload = self.request("POST", "/api/codes", body=body)
                self.assertEqual(status, 201, payload)
                self.assertEqual(payload["code"]["category"], expected_category)
                self.assertEqual(payload["code"]["source"], "")

        # 來源前後的空白與全形空白會收斂；邊界 40 字可通過。
        status, payload = self.create(
            code=self.unique_code(), category="drink", source="  " + "冰" * 40 + "  "
        )
        self.assertEqual(status, 201, payload)
        self.assertEqual(payload["code"]["source"], "冰" * 40)


class LegacyDatabaseMigrationTests(unittest.TestCase):
    def test_old_database_gains_category_and_source_columns(self) -> None:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "legacy.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                """
                CREATE TABLE codes (
                    id TEXT PRIMARY KEY,
                    game TEXT NOT NULL,
                    code TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL CHECK (kind IN ('single', 'multi')),
                    note TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL CHECK (status IN ('available', 'claimed', 'used')),
                    created_at INTEGER NOT NULL,
                    used_at INTEGER,
                    claimed_at INTEGER,
                    claim_expires_at INTEGER,
                    claim_token_hash TEXT,
                    owner_token_hash TEXT NOT NULL,
                    code_hash TEXT NOT NULL
                );
                CREATE UNIQUE INDEX idx_codes_code_hash ON codes (code_hash);
                CREATE INDEX idx_codes_status ON codes (status);
                CREATE INDEX idx_codes_created_at ON codes (created_at DESC);
                """
            )
            conn.execute(
                """
                INSERT INTO codes (
                    id, game, code, kind, note, status, created_at,
                    owner_token_hash, code_hash
                ) VALUES (?, ?, ?, 'single', '舊資料', 'available', ?, ?, ?)
                """,
                ("abcdef123456", "鳴潮", "OLD-CODE-0001", 1700000000000, "h" * 64, "a" * 64),
            )
            conn.commit()
            conn.close()

            # Store 初始化時要就地補欄位，舊資料自動視為一般序號，不能整庫重建。
            store = Store(db_path)
            cards, _ = store.list_codes({}, {})
            legacy = next(card for card in cards if card["id"] == "abcdef123456")
            self.assertEqual(legacy["game"], "鳴潮")
            self.assertEqual(legacy["note"], "舊資料")
            self.assertEqual(legacy["category"], "standard")
            self.assertEqual(legacy["source"], "")

            card, _, _ = store.create_code(
                game="鳴潮",
                code="DRINK-CODE-0001",
                kind="single",
                note="",
                owner_tokens={},
                category="drink",
                source="7-ELEVEN 杯套",
            )
            self.assertEqual(card["category"], "drink")
            self.assertEqual(card["source"], "7-ELEVEN 杯套")

            # 再次啟動不應重複 ALTER 失敗，且資料保持完整。
            reopened = Store(db_path)
            cards, _ = reopened.list_codes({}, {})
            self.assertEqual({card["category"] for card in cards}, {"standard", "drink"})
            self.assertEqual(len(cards), 2)


class ExpiryTests(ServerTestCase):
    claim_ttl = 1

    def test_expired_claim_auto_releases_and_old_token_loses_power(self) -> None:
        status, created = self.create()
        self.assertEqual(status, 201)
        code_id = created["code"]["id"]

        status, claimed = self.claim(code_id)
        self.assertEqual(status, 200)
        old_token = claimed["claim_token"]
        self.assertEqual(claimed["code"]["remaining_seconds"], 1)

        # 保留期間別人不可以搶，也不能用別人的名義標記。
        status, blocked = self.claim(code_id)
        self.assertEqual(status, 409)

        time.sleep(1.15)

        # 到期後自動回到可用，序號在列表上仍然隱藏。
        status, listing = self.list_codes(claim_tokens={code_id: old_token})
        view = self.find(listing, code_id)
        assert view is not None
        self.assertEqual(view["status"], "available")
        self.assertIsNone(view["code"])
        self.assertFalse(view["claimed_by_me"])
        self.assertIsNone(view["claim_expires_at"])

        # 新的人可以重新領取，舊憑證不能再放回或標記。
        status, reclaimed = self.claim(code_id)
        self.assertEqual(status, 200)
        new_token = reclaimed["claim_token"]
        status, stale_release = self.action(code_id, "release", old_token)
        self.assertEqual(status, 409)
        status, stale_use = self.action(code_id, "use", old_token)
        self.assertEqual(status, 409)
        status, used = self.action(code_id, "use", new_token)
        self.assertEqual(status, 200)


class ConcurrencyTests(ServerTestCase):
    def test_only_one_of_many_concurrent_claims_wins(self) -> None:
        status, created = self.create()
        self.assertEqual(status, 201)
        code_id = created["code"]["id"]
        workers = 12

        barrier = threading.Barrier(workers)

        def try_claim(_: int) -> tuple[int, Any]:
            barrier.wait(timeout=10)
            return self.claim(code_id)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(try_claim, range(workers)))

        winners = [payload for status_code, payload in results if status_code == 200]
        losers = [payload for status_code, payload in results if status_code == 409]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), workers - 1)
        self.assertTrue(winners[0]["claim_token"])
        self.assertTrue(winners[0]["code"]["code"])
        self.assertEqual(winners[0]["code"]["status"], "claimed")

        # 最終資料庫狀態一致：仍然只有一位領取者，且可正確完成流程。
        status, listing = self.list_codes()
        self.assertEqual(self.find(listing, code_id)["status"], "claimed")
        status, used = self.action(code_id, "use", winners[0]["claim_token"])
        self.assertEqual(status, 200)
        self.assertEqual(used["code"]["status"], "used")


class InviteFlowTests(ServerTestCase):
    invite_event = {
        **BASE_INVITE_EVENT,
        "ends_at": int(time.time() * 1000) + 30 * 24 * 3600 * 1000,
    }

    # -- helpers -----------------------------------------------------------

    def setUp(self) -> None:
        conn = self.server.store.connect()
        try:
            conn.execute("DELETE FROM invite_helps")
            conn.execute("DELETE FROM invites")
            conn.execute("DELETE FROM invite_helper_usage")
        finally:
            conn.close()

    def new_client(self) -> str:
        return secrets.token_hex(24)

    def new_code(self) -> str:
        return secrets.token_hex(4).upper()

    def invite_request(
        self,
        method: str,
        path: str,
        token: str | None = None,
        body: Any = None,
    ) -> tuple[int, Any]:
        headers = {"X-Client-Token": token} if token is not None else {}
        return self.request(method, path, body=body, headers=headers)

    def create_invite(
        self,
        token: str,
        *,
        code: str | None = None,
        kind: str = "activity",
        download_code: str | None = None,
        slots: int | None = None,
        nickname: str = "小玉",
        note: str = "還差一點，謝謝！",
        link: str | None = None,
    ) -> tuple[int, Any, str, str | None]:
        code = code or self.new_code()
        if link is None:
            if kind == "download":
                download_code = download_code or self.new_code()
                link = (
                    "https://azurpromilia.jimi-global.com/"
                    f"?inviteCode={code}&downloadInviteCode={download_code}#explore"
                )
            else:
                link = f"https://azurpromilia.jimi-global.com/?inviteCode={code}#explore"
        if slots is None:
            slots = 3 if kind == "download" else 6
        status, payload = self.invite_request(
            "POST",
            "/api/invites",
            token,
            {"link": link, "nickname": nickname, "note": note, "slots": slots},
        )
        return status, payload, code, download_code

    def list_invites(self, token: str) -> tuple[int, Any]:
        return self.invite_request("GET", "/api/invites", token)

    def help_invite(self, token: str, invite_id: str) -> tuple[int, Any]:
        return self.invite_request("POST", f"/api/invites/{invite_id}/help", token, {})

    def delete_invite(self, token: str | None, invite_id: str) -> tuple[int, Any]:
        return self.invite_request("DELETE", f"/api/invites/{invite_id}", token)

    def find_invite(self, state: dict[str, Any], invite_id: str) -> dict[str, Any] | None:
        for item in state["invites"]:
            if item["id"] == invite_id:
                return item
        return None

    # -- tests -------------------------------------------------------------

    def test_requires_client_token_and_starts_empty(self) -> None:
        status, payload = self.invite_request("GET", "/api/invites")
        self.assertEqual(status, 400)
        self.assertIn("瀏覽器識別碼", payload["error"])

        status, payload = self.list_invites("too-short")
        self.assertEqual(status, 400)

        token = self.new_client()
        status, payload = self.list_invites(token)
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["invites"], [])
        self.assertEqual(payload["event"]["key"], BASE_INVITE_EVENT["key"])
        self.assertEqual(payload["event"]["game"], "藍色星原：旅謠")
        self.assertFalse(payload["event"]["ended"])
        self.assertEqual(payload["helper"]["activity_used"], 0)
        self.assertEqual(payload["helper"]["activity_limit"], 8)
        self.assertEqual(payload["helper"]["download_used"], 0)
        self.assertEqual(payload["helper"]["download_limit"], 1)
        self.assertIsInstance(payload["server_now"], int)

    def test_link_validation(self) -> None:
        token = self.new_client()
        bad_links = [
            (None, "邀請連結"),
            ("", "邀請連結"),
            ("沒有連結", "找不到連結"),
            ("https://evil.example/?inviteCode=ABCD1234#explore", "只接受"),
            ("https://azurpromilia.jimi-global.com.evil.example/?inviteCode=ABCD1234", "只接受"),
            ("https://azurpromilia.jimi-global.com/home/news?inviteCode=ABCD1234", "活動首頁"),
            ("https://azurpromilia.jimi-global.com/?inviteCode=ABC#explore", "inviteCode"),
            ("https://azurpromilia.jimi-global.com/?downloadInviteCode=ABCD1234#explore", "inviteCode"),
            (
                "https://azurpromilia.jimi-global.com/?inviteCode=ABCD1234&downloadInviteCode=XYZ#explore",
                "downloadInviteCode",
            ),
            (
                "https://azurpromilia.jimi-global.com/?inviteCode=ABCD1234&downloadInviteCode=ABCD1234#explore",
                "不可與邀請碼相同",
            ),
        ]
        for link, message_part in bad_links:
            with self.subTest(link=link):
                status, payload = self.invite_request(
                    "POST",
                    "/api/invites",
                    token,
                    {"link": link, "nickname": "", "note": "", "slots": 6},
                )
                self.assertEqual(status, 400, payload)
                self.assertIn(message_part, payload["error"])

        # Missing / malformed client token is rejected before touching the DB.
        status, payload = self.invite_request(
            "POST",
            "/api/invites",
            None,
            {
                "link": "https://azurpromilia.jimi-global.com/?inviteCode=ABCD1234#explore",
                "slots": 6,
            },
        )
        self.assertEqual(status, 400)
        self.assertEqual(self.list_invites(token)[1]["invites"], [])

    def test_create_canonicalization_duplicate_and_field_limits(self) -> None:
        owner = self.new_client()
        other = self.new_client()
        code = self.new_code()
        lower = code.lower()
        messy_link = (
            f"快來幫我！ http://azurpromilia.jimi-global.com/m/?utm_source=share&inviteCode={lower}"
            "&utm_medium=x#explore 。"
        )
        status, payload, _, _ = self.create_invite(
            owner,
            link=messy_link,
            slots=6,
            nickname="  小   玉  ",
            note="  還差 2 次，謝謝！  ",
        )
        self.assertEqual(status, 201, payload)
        invite = payload["invite"]
        invite_id = invite["id"]
        self.assertRegex(invite_id, r"^[0-9a-f]{12}$")
        self.assertEqual(invite["kind"], "activity")
        self.assertEqual(invite["invite_code"], code)
        self.assertIsNone(invite["download_code"])
        self.assertEqual(
            invite["url"], f"https://azurpromilia.jimi-global.com/?inviteCode={code}#explore"
        )
        self.assertEqual(invite["nickname"], "小 玉")
        self.assertEqual(invite["note"], "還差 2 次，謝謝！")
        self.assertEqual(invite["slots_total"], 6)
        self.assertEqual(invite["slots_filled"], 0)
        self.assertEqual(invite["slots_remaining"], 6)
        self.assertEqual(invite["status"], "open")
        self.assertTrue(invite["owned_by_me"])
        self.assertFalse(invite["helped_by_me"])
        self.assertEqual(payload["state"]["helper"]["activity_used"], 0)

        state = payload["state"]
        self.assertEqual(len(state["invites"]), 1)
        self.assertTrue(self.find_invite(state, invite_id)["owned_by_me"])

        # 另一個瀏覽器看到同一則，但不是自己的。
        status, listing = self.list_invites(other)
        self.assertEqual(status, 200)
        seen = self.find_invite(listing, invite_id)
        self.assertFalse(seen["owned_by_me"])
        self.assertFalse(seen["helped_by_me"])

        # 同一連結（不同寫法）不可重複張貼。
        duplicate_link = (
            f"https://azurpromilia.jimi-global.com/?inviteCode={lower}&utm_campaign=again#explore"
        )
        status, payload = self.invite_request(
            "POST", "/api/invites", other, {"link": duplicate_link, "slots": 3}
        )
        self.assertEqual(status, 409)
        self.assertIn("已經在互點清單上", payload["error"])

        # 下載連結：同一邀請碼可以另外徵求下載助力，會正規化成含兩個代碼的網址。
        download_code = self.new_code()
        download_link = (
            f"https://azurpromilia.jimi-global.com/?inviteCode={code}"
            f"&amp;downloadInviteCode={download_code.lower()}#explore"
        )
        status, payload, _, _ = self.create_invite(
            owner, link=download_link, kind="download", slots=2, nickname="", note=""
        )
        self.assertEqual(status, 201, payload)
        download = payload["invite"]
        self.assertEqual(download["kind"], "download")
        self.assertEqual(download["invite_code"], code)
        self.assertEqual(download["download_code"], download_code)
        self.assertEqual(
            download["url"],
            "https://azurpromilia.jimi-global.com/"
            f"?inviteCode={code}&downloadInviteCode={download_code}#explore",
        )
        self.assertEqual(download["nickname"], "")
        self.assertEqual(download["slots_total"], 2)

        status, payload, _, _ = self.create_invite(owner, link=download_link, kind="download")
        self.assertEqual(status, 409)

        # 欄位驗證
        for slots, message_part in [
            (0, "介於 1 到 6"),
            (7, "介於 1 到 6"),
            (True, "格式不正確"),
            ("abc", "格式不正確"),
        ]:
            with self.subTest(kind="activity", slots=slots):
                status, payload, _, _ = self.create_invite(
                    self.new_client(), slots=slots
                )
                self.assertEqual(status, 400, payload)
                self.assertIn(message_part, payload["error"])

        status, payload = self.invite_request(
            "POST",
            "/api/invites",
            self.new_client(),
            {
                "link": f"https://azurpromilia.jimi-global.com/?inviteCode={self.new_code()}#explore",
                "slots": None,
            },
        )
        self.assertEqual(status, 400)
        self.assertIn("格式不正確", payload["error"])

        for slots in (0, 4):
            with self.subTest(kind="download", slots=slots):
                status, payload, _, _ = self.create_invite(
                    self.new_client(), kind="download", slots=slots
                )
                self.assertEqual(status, 400, payload)
                self.assertIn("介於 1 到 3", payload["error"])

        long_nickname = "星" * 21
        status, payload, _, _ = self.create_invite(self.new_client(), nickname=long_nickname)
        self.assertEqual(status, 400)
        self.assertIn("稱呼最多 20", payload["error"])

        status, payload, _, _ = self.create_invite(self.new_client(), note="x" * 61)
        self.assertEqual(status, 400)
        self.assertIn("留言最多 60", payload["error"])

        status, payload, _, _ = self.create_invite(self.new_client(), nickname="小\n玉")
        self.assertEqual(status, 400)
        self.assertIn("控制字元", payload["error"])

    def test_activity_help_flow(self) -> None:
        owner = self.new_client()
        helper1 = self.new_client()
        helper2 = self.new_client()
        helper3 = self.new_client()

        status, payload, _, _ = self.create_invite(owner, slots=2, nickname="小玉", note="一起拿獎勵")
        self.assertEqual(status, 201, payload)
        invite_id = payload["invite"]["id"]

        # 不能幫自己助力，也不會扣額度。
        status, payload = self.help_invite(owner, invite_id)
        self.assertEqual(status, 400)
        self.assertIn("不能幫自己", payload["error"])
        self.assertEqual(self.list_invites(owner)[1]["helper"]["activity_used"], 0)

        # helper1 說明
        listing = self.list_invites(helper1)[1]
        card = self.find_invite(listing, invite_id)
        self.assertEqual(card["slots_remaining"], 2)
        self.assertFalse(card["helped_by_me"])
        self.assertFalse(card["owned_by_me"])

        status, payload = self.help_invite(helper1, invite_id)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["applied_invite_id"], invite_id)
        self.assertFalse(payload["bonus_activity_applied"])
        state = payload["state"]
        card = self.find_invite(state, invite_id)
        self.assertEqual(card["slots_filled"], 1)
        self.assertEqual(card["slots_remaining"], 1)
        self.assertEqual(card["status"], "open")
        self.assertTrue(card["helped_by_me"])
        self.assertEqual(state["helper"]["activity_used"], 1)
        self.assertEqual(state["helper"]["activity_remaining"], 7)
        self.assertEqual(state["helper"]["download_used"], 0)

        # 同一個人重複回報 → 409，額度不重複扣。
        status, payload = self.help_invite(helper1, invite_id)
        self.assertEqual(status, 409)
        self.assertIn("已經回報過", payload["error"])
        self.assertEqual(self.list_invites(helper1)[1]["helper"]["activity_used"], 1)

        # 分享者看到進度，但 helped_by_me 仍是 False。
        owner_state = self.list_invites(owner)[1]
        card = self.find_invite(owner_state, invite_id)
        self.assertTrue(card["owned_by_me"])
        self.assertEqual(card["slots_filled"], 1)
        self.assertFalse(card["helped_by_me"])
        self.assertEqual(owner_state["helper"]["activity_used"], 0)

        # 第二個人補滿 → 額滿；第三人不能再回報。
        status, payload = self.help_invite(helper2, invite_id)
        self.assertEqual(status, 200, payload)
        card = self.find_invite(payload["state"], invite_id)
        self.assertEqual(card["slots_filled"], 2)
        self.assertEqual(card["slots_remaining"], 0)
        self.assertEqual(card["status"], "full")
        self.assertEqual(payload["state"]["helper"]["activity_used"], 1)

        status, payload = self.help_invite(helper3, invite_id)
        self.assertEqual(status, 409)
        self.assertIn("已經額滿", payload["error"])
        self.assertEqual(self.list_invites(helper3)[1]["helper"]["activity_used"], 0)

        # helper1 的清單也同步顯示額滿且自己已回報。
        card = self.find_invite(self.list_invites(helper1)[1], invite_id)
        self.assertEqual(card["status"], "full")
        self.assertTrue(card["helped_by_me"])

        # 不存在的邀請
        status, payload = self.help_invite(helper3, "0" * 12)
        self.assertEqual(status, 404)

    def test_download_help_bonus_and_limits(self) -> None:
        owner = self.new_client()
        helper = self.new_client()
        helper2 = self.new_client()
        helper3 = self.new_client()
        other_owner = self.new_client()
        code = self.new_code()

        status, payload, _, _ = self.create_invite(owner, code=code, kind="activity", slots=2)
        self.assertEqual(status, 201, payload)
        activity_id = payload["invite"]["id"]

        status, payload, _, _ = self.create_invite(owner, code=code, kind="download", slots=2)
        self.assertEqual(status, 201, payload)
        download_id = payload["invite"]["id"]

        # 公告：下載助力同時計入活動助力；若對方也張貼了同邀請碼的活動助力，會一併幫忙。
        status, payload = self.help_invite(helper, download_id)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["bonus_activity_applied"])
        state = payload["state"]
        download = self.find_invite(state, download_id)
        activity = self.find_invite(state, activity_id)
        self.assertEqual(download["slots_filled"], 1)
        self.assertEqual(activity["slots_filled"], 1)
        self.assertTrue(download["helped_by_me"])
        self.assertTrue(activity["helped_by_me"])
        self.assertEqual(state["helper"]["activity_used"], 1)
        self.assertEqual(state["helper"]["download_used"], 1)
        self.assertEqual(state["helper"]["activity_remaining"], 7)
        self.assertEqual(state["helper"]["download_remaining"], 0)

        # 已被下載助力自動計入的活動貼文，不能再重複回報。
        status, payload = self.help_invite(helper, activity_id)
        self.assertEqual(status, 409)
        self.assertIn("已經回報過", payload["error"])

        # 下載額度只能用一次。
        status, payload, _, _ = self.create_invite(other_owner, kind="download", slots=1)
        self.assertEqual(status, 201, payload)
        other_download_id = payload["invite"]["id"]
        status, payload = self.help_invite(helper, other_download_id)
        self.assertEqual(status, 409)
        self.assertIn("下載助力次數已用完", payload["error"])

        # 第二個下載助力把下載貼文與活動貼文都補滿。
        status, payload = self.help_invite(helper2, download_id)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["bonus_activity_applied"])
        state = payload["state"]
        self.assertEqual(self.find_invite(state, download_id)["slots_filled"], 2)
        self.assertEqual(self.find_invite(state, activity_id)["slots_filled"], 2)
        self.assertEqual(self.find_invite(state, download_id)["status"], "full")
        self.assertEqual(self.find_invite(state, activity_id)["status"], "full")
        self.assertEqual(state["helper"]["activity_used"], 1)
        self.assertEqual(state["helper"]["download_used"], 1)

        # 對方沒有張貼活動助力時，只計入下載與自己的活動額度，bonus 為 False。
        lone_owner = self.new_client()
        status, payload, _, _ = self.create_invite(lone_owner, kind="download", slots=1)
        self.assertEqual(status, 201, payload)
        lone_id = payload["invite"]["id"]
        status, payload = self.help_invite(helper3, lone_id)
        self.assertEqual(status, 200, payload)
        self.assertFalse(payload["bonus_activity_applied"])
        self.assertEqual(payload["state"]["helper"]["activity_used"], 1)
        self.assertEqual(payload["state"]["helper"]["download_used"], 1)

    def test_helper_quotas_eight_activity_and_one_download(self) -> None:
        helper = self.new_client()
        ids: list[str] = []
        for _ in range(9):
            owner = self.new_client()
            status, payload, _, _ = self.create_invite(owner, slots=1)
            self.assertEqual(status, 201, payload)
            ids.append(payload["invite"]["id"])

        for invite_id in ids[:8]:
            status, payload = self.help_invite(helper, invite_id)
            self.assertEqual(status, 200, payload)

        status, payload = self.help_invite(helper, ids[8])
        self.assertEqual(status, 409)
        self.assertIn("活動助力次數已用完", payload["error"])
        state = self.list_invites(helper)[1]
        self.assertEqual(state["helper"]["activity_used"], 8)
        self.assertEqual(state["helper"]["activity_remaining"], 0)
        self.assertEqual(self.find_invite(state, ids[8])["slots_filled"], 0)
        self.assertFalse(self.find_invite(state, ids[8])["helped_by_me"])

        # 下載助力消耗 1 次下載額度 + 1 次活動額度，兩者都不能超用。
        dl_helper = self.new_client()
        download_ids: list[str] = []
        for _ in range(2):
            status, payload, _, _ = self.create_invite(self.new_client(), kind="download", slots=1)
            self.assertEqual(status, 201, payload)
            download_ids.append(payload["invite"]["id"])

        status, payload = self.help_invite(dl_helper, download_ids[0])
        self.assertEqual(status, 200, payload)
        status, payload = self.help_invite(dl_helper, download_ids[1])
        self.assertEqual(status, 409)
        self.assertIn("下載助力次數已用完", payload["error"])
        state = self.list_invites(dl_helper)[1]
        self.assertEqual(state["helper"]["download_used"], 1)
        self.assertEqual(state["helper"]["activity_used"], 1)

        activity_ids: list[str] = []
        for _ in range(8):
            status, payload, _, _ = self.create_invite(self.new_client(), slots=1)
            self.assertEqual(status, 201, payload)
            activity_ids.append(payload["invite"]["id"])

        for invite_id in activity_ids[:7]:
            status, payload = self.help_invite(dl_helper, invite_id)
            self.assertEqual(status, 200, payload)
        status, payload = self.help_invite(dl_helper, activity_ids[7])
        self.assertEqual(status, 409)
        self.assertIn("活動助力次數已用完", payload["error"])
        state = self.list_invites(dl_helper)[1]
        self.assertEqual(state["helper"]["activity_used"], 8)
        self.assertEqual(state["helper"]["download_used"], 1)

    def test_delete_ownership_and_cascade(self) -> None:
        owner = self.new_client()
        helper = self.new_client()
        stranger = self.new_client()
        status, payload, _, _ = self.create_invite(owner, slots=2)
        self.assertEqual(status, 201, payload)
        invite_id = payload["invite"]["id"]

        status, payload = self.help_invite(helper, invite_id)
        self.assertEqual(status, 200, payload)

        status, payload = self.delete_invite(None, invite_id)
        self.assertEqual(status, 400)
        status, payload = self.delete_invite(helper, invite_id)
        self.assertEqual(status, 403)
        self.assertIn("只能刪除自己", payload["error"])
        status, payload = self.delete_invite(stranger, invite_id)
        self.assertEqual(status, 403)
        self.assertIsNotNone(self.find_invite(self.list_invites(owner)[1], invite_id))

        status, payload = self.delete_invite(owner, invite_id)
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload["ok"])
        self.assertIsNone(self.find_invite(payload["state"], invite_id))
        self.assertIsNone(self.find_invite(self.list_invites(stranger)[1], invite_id))

        # 已刪除的貼文不能再回報，也不能再刪一次。
        status, payload = self.help_invite(stranger, invite_id)
        self.assertEqual(status, 404)
        status, payload = self.delete_invite(owner, invite_id)
        self.assertEqual(status, 404)

        # 刪文不會退還已消耗的助力額度（活動頁的助力早已送出）。
        self.assertEqual(self.list_invites(helper)[1]["helper"]["activity_used"], 1)

    def test_event_ended_blocks_create_and_help_but_allows_delete(self) -> None:
        owner = self.new_client()
        helper = self.new_client()
        status, payload, _, _ = self.create_invite(owner, slots=2)
        self.assertEqual(status, 201, payload)
        invite_id = payload["invite"]["id"]

        original_end = self.server.store.invite_event["ends_at"]
        try:
            self.server.store.invite_event["ends_at"] = int(time.time() * 1000) - 1000

            status, listing = self.list_invites(owner)
            self.assertEqual(status, 200)
            self.assertTrue(listing["event"]["ended"])
            self.assertIsNotNone(self.find_invite(listing, invite_id))

            status, payload, _, _ = self.create_invite(self.new_client(), slots=1)
            self.assertEqual(status, 410)
            self.assertIn("活動已結束", payload["error"])

            status, payload = self.help_invite(helper, invite_id)
            self.assertEqual(status, 410)
            self.assertIn("活動已結束", payload["error"])

            status, payload = self.delete_invite(owner, invite_id)
            self.assertEqual(status, 200, payload)
            self.assertIsNone(self.find_invite(payload["state"], invite_id))
        finally:
            self.server.store.invite_event["ends_at"] = original_end

        # 活動恢復（測試還原）後可再正常使用。
        status, payload, _, _ = self.create_invite(owner, slots=1)
        self.assertEqual(status, 201, payload)

    def test_concurrent_help_only_one_wins_last_slot(self) -> None:
        owner = self.new_client()
        status, payload, _, _ = self.create_invite(owner, slots=1)
        self.assertEqual(status, 201, payload)
        invite_id = payload["invite"]["id"]

        helpers = [self.new_client() for _ in range(10)]
        barrier = threading.Barrier(len(helpers))

        def attempt(token: str) -> tuple[int, Any]:
            barrier.wait(timeout=10)
            return self.invite_request("POST", f"/api/invites/{invite_id}/help", token, {})

        with concurrent.futures.ThreadPoolExecutor(max_workers=len(helpers)) as pool:
            results = list(pool.map(attempt, helpers))

        winners = [payload for status_code, payload in results if status_code == 200]
        losers = [payload for status_code, payload in results if status_code == 409]
        self.assertEqual(len(winners), 1, results)
        self.assertEqual(len(losers), 9)

        state = self.list_invites(owner)[1]
        card = self.find_invite(state, invite_id)
        self.assertEqual(card["slots_filled"], 1)
        self.assertEqual(card["status"], "full")

        used = [
            self.list_invites(token)[1]["helper"]["activity_used"] for token in helpers
        ]
        self.assertEqual(sum(used), 1, used)
        self.assertEqual(used.count(1), 1)


if __name__ == "__main__":
    unittest.main()
