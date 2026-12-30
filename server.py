#!/usr/bin/env python3
"""序號小站 — 零依賴的線上遊戲序號分享看板。

使用 Python 標準庫（http.server + sqlite3）即可執行：
    python server.py --open

功能重點：
* 一次性序號預設隱藏，領取後才顯示，並保留 10 分鐘。
* 兌換完成可標記「已使用」，序號會立即從資料庫移除，不再顯示。
* 多人可用的序號直接顯示，不進入領取流程。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DB_PATH = BASE_DIR / "data" / "codes.db"

CLAIM_TTL_SECONDS = 10 * 60
MAX_BODY_BYTES = 64 * 1024
MAX_GAME_LENGTH = 40
MAX_CODE_LENGTH = 120
MAX_NOTE_LENGTH = 200
MAX_SOURCE_LENGTH = 40
ID_PATTERN = re.compile(r"^[0-9a-f]{12}$")
CODE_NOISE_PATTERN = re.compile(r"[\s\-‐‑‒–—―－]+")
GAME_KEY_NOISE_PATTERN = re.compile(r"[\s:：·・\-－—―]+")

# 序號類型（來源）。standard 為一般序號；其餘會顯示類型徽章，並可填「來源／合作品牌」。
CODE_CATEGORIES: dict[str, str] = {
    "standard": "一般序號",
    "drink": "飲料合作",
    "retail": "通路合作",
    "event": "實體活動",
}

# 常見簡稱／錯字自動歸到同一個遊戲專區，避免「星鐵」「星穹鐵道」被拆成兩區。
GAME_CANONICAL: dict[str, str] = {
    "鳴潮": "鳴潮",
    "wutheringwaves": "鳴潮",
    "終末地": "明日方舟：終末地",
    "明日方舟終末地": "明日方舟：終末地",
    "明日方舟：終末地": "明日方舟：終末地",
    "星芎鐵道": "崩壞：星穹鐵道",
    "星穹鐵道": "崩壞：星穹鐵道",
    "崩壞星穹鐵道": "崩壞：星穹鐵道",
    "崩壞星芎鐵道": "崩壞：星穹鐵道",
    "崩壞：星穹鐵道": "崩壞：星穹鐵道",
    "星鐵": "崩壞：星穹鐵道",
    "崩鐵": "崩壞：星穹鐵道",
    "星穹": "崩壞：星穹鐵道",
    "原神": "原神",
    "絕區零": "絕區零",
    "zenlesszonezero": "絕區零",
    "明日方舟": "明日方舟",
    "arknights": "明日方舟",
}

INVITE_HOST = "azurpromilia.jimi-global.com"
INVITE_CODE_PATTERN = re.compile(r"^[A-Z0-9]{8}$")
CLIENT_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{24,128}$")
INVITE_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+")

# 邀請連結互點模式的活動設定。日後要新增其他活動，可在此新增設定並在 API 指定 event_key。
INVITE_EVENTS: dict[str, dict[str, Any]] = {
    "azur-promilia-202612": {
        "key": "azur-promilia-202612",
        "game": "藍色星原：旅謠",
        "title": "集結，勇闖奇波巢穴",
        "event_url": "https://azurpromilia.jimi-global.com/",
        "ends_at": int(
            datetime(2026, 12, 31, 12, 0, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000
        ),
        "activity_slots_max": 6,
        "download_slots_max": 3,
        "helper_activity_limit": 8,
        "helper_download_limit": 1,
        "nickname_max": 20,
        "note_max": 60,
    }
}
DEFAULT_INVITE_EVENT_KEY = "azur-promilia-202612"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; style-src 'self'; "
        "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

STATIC_ROUTES: dict[str, tuple[str, str]] = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/data/featured-games.json": ("data/featured-games.json", "application/json; charset=utf-8"),
    "/assets/games/silver-palace.webp": ("assets/games/silver-palace.webp", "image/webp"),
    "/assets/games/wuwa.webp": ("assets/games/wuwa.webp", "image/webp"),
    "/assets/games/tos.webp": ("assets/games/tos.webp", "image/webp"),
    "/assets/games/brown-dust-2.webp": ("assets/games/brown-dust-2.webp", "image/webp"),
    "/assets/games/genshin.webp": ("assets/games/genshin.webp", "image/webp"),
    "/assets/games/azur-promilia.webp": ("assets/games/azur-promilia.webp", "image/webp"),
    "/invite": ("invite.html", "text/html; charset=utf-8"),
    "/invite.html": ("invite.html", "text/html; charset=utf-8"),
    "/invite.css": ("invite.css", "text/css; charset=utf-8"),
    "/invite.js": ("invite.js", "text/javascript; charset=utf-8"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS codes (
    id               TEXT PRIMARY KEY,
    game             TEXT NOT NULL,
    code             TEXT NOT NULL DEFAULT '',
    kind             TEXT NOT NULL CHECK (kind IN ('single', 'multi')),
    category         TEXT NOT NULL DEFAULT 'standard',
    source           TEXT NOT NULL DEFAULT '',
    note             TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL CHECK (status IN ('available', 'claimed', 'used')),
    created_at       INTEGER NOT NULL,
    used_at          INTEGER,
    claimed_at       INTEGER,
    claim_expires_at INTEGER,
    claim_token_hash TEXT,
    owner_token_hash TEXT NOT NULL,
    code_hash        TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_codes_code_hash ON codes (code_hash);
CREATE INDEX IF NOT EXISTS idx_codes_status ON codes (status);
CREATE INDEX IF NOT EXISTS idx_codes_created_at ON codes (created_at DESC);

-- 邀請連結互點：貼文、已回報助力的匿名瀏覽器、以及每位瀏覽器的助力額度。
CREATE TABLE IF NOT EXISTS invites (
    id               TEXT PRIMARY KEY,
    event_key        TEXT NOT NULL,
    kind             TEXT NOT NULL CHECK (kind IN ('activity', 'download')),
    invite_code      TEXT NOT NULL,
    download_code    TEXT NOT NULL DEFAULT '',
    nickname         TEXT NOT NULL DEFAULT '',
    note             TEXT NOT NULL DEFAULT '',
    slots_total      INTEGER NOT NULL,
    slots_filled     INTEGER NOT NULL DEFAULT 0,
    owner_token_hash TEXT NOT NULL,
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_invites_unique
    ON invites (event_key, kind, invite_code, download_code);
CREATE INDEX IF NOT EXISTS idx_invites_event
    ON invites (event_key, created_at DESC);

CREATE TABLE IF NOT EXISTS invite_helps (
    invite_id   TEXT NOT NULL,
    helper_hash TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('activity', 'download')),
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (invite_id, helper_hash),
    FOREIGN KEY (invite_id) REFERENCES invites (id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_invite_helps_helper
    ON invite_helps (helper_hash, kind);

CREATE TABLE IF NOT EXISTS invite_helper_usage (
    event_key     TEXT NOT NULL,
    helper_hash   TEXT NOT NULL,
    activity_used INTEGER NOT NULL DEFAULT 0,
    download_used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (event_key, helper_hash)
);
"""


class ApiError(Exception):
    """可預期、可以安全回傳給前端的錯誤。"""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def now_ms() -> int:
    return int(time.time() * 1000)


# ---------------------------------------------------------------------------
# 精選兌換碼的新鮮度
# ---------------------------------------------------------------------------

FEATURED_DATA_FILE = STATIC_DIR / "data" / "featured-games.json"
FEATURED_AGING_HOURS = 24
FEATURED_STALE_HOURS = 72


def featured_freshness(data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """依 updated_at 判斷精選資料是新鮮、待留意或已過期。

    - fresh：未滿 aging_hours（預設 24 小時）
    - aging：介於 aging_hours 與 stale_hours 之間
    - stale：超過 stale_hours（預設 72 小時），前端會顯示明顯的過期警告
    - unknown：缺少或無法解析 updated_at
    """
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    config = data.get("freshness") if isinstance(data.get("freshness"), dict) else {}
    aging_hours = config.get("aging_hours")
    if isinstance(aging_hours, bool) or not isinstance(aging_hours, (int, float)) or aging_hours <= 0:
        aging_hours = FEATURED_AGING_HOURS
    stale_hours = config.get("stale_hours")
    if isinstance(stale_hours, bool) or not isinstance(stale_hours, (int, float)) or stale_hours < aging_hours:
        stale_hours = max(FEATURED_STALE_HOURS, aging_hours)

    updated_raw = data.get("updated_at")
    result: dict[str, Any] = {
        "status": "unknown",
        "age_hours": None,
        "updated_at": updated_raw if isinstance(updated_raw, str) else None,
        "aging_hours": aging_hours,
        "stale_hours": stale_hours,
        "checked_at": current.isoformat(timespec="seconds"),
    }
    if not isinstance(updated_raw, str):
        return result
    try:
        updated = datetime.fromisoformat(updated_raw)
    except ValueError:
        return result
    if updated.tzinfo is None:
        return result

    age_hours = max(0.0, (current - updated).total_seconds() / 3600)
    result["age_hours"] = round(age_hours, 2)
    if age_hours >= stale_hours:
        result["status"] = "stale"
    elif age_hours >= aging_hours:
        result["status"] = "aging"
    else:
        result["status"] = "fresh"
    return result


def load_featured_payload(now: datetime | None = None) -> dict[str, Any]:
    """讀取 static/data/featured-games.json，附上伺服器端計算的新鮮度。"""
    try:
        data = json.loads(FEATURED_DATA_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise ApiError(503, "精選兌換碼資料暫時無法載入，請稍後再試。") from None
    if not isinstance(data, dict) or not isinstance(data.get("games"), list):
        raise ApiError(503, "精選兌換碼資料格式不正確，請稍後再試。")
    current = now or datetime.now(timezone.utc)
    payload = dict(data)
    payload["freshness"] = featured_freshness(data, current)
    payload["server_now"] = int(current.timestamp() * 1000)
    return payload


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_code(value: str) -> str:
    """用於比對重複序號：忽略空白與連字號、不分大小寫。"""
    return CODE_NOISE_PATTERN.sub("", value).upper()


def safe_compare(token: str, expected_hash: str | None) -> bool:
    if not token or not expected_hash:
        return False
    return hmac.compare_digest(sha256_text(token), expected_hash)


# ---------------------------------------------------------------------------
# 輸入驗證
# ---------------------------------------------------------------------------


def clean_game(value: Any) -> str:
    if not isinstance(value, str):
        raise ApiError(400, "請填寫遊戲名稱。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ApiError(400, "遊戲名稱不可以包含換行或控制字元。")
    game = re.sub(r"[ \u3000]{2,}", " ", value).strip()
    if not game:
        raise ApiError(400, "請填寫遊戲名稱。")
    if len(game) > MAX_GAME_LENGTH:
        raise ApiError(400, f"遊戲名稱最多 {MAX_GAME_LENGTH} 個字。")
    key = GAME_KEY_NOISE_PATTERN.sub("", game).lower()
    return GAME_CANONICAL.get(key, game)


def clean_code(value: Any) -> str:
    if not isinstance(value, str):
        raise ApiError(400, "請貼上要分享的序號。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ApiError(400, "序號不可以包含換行或控制字元。")
    code = value.strip()
    if not code or not normalize_code(code):
        raise ApiError(400, "請貼上要分享的序號。")
    if len(code) > MAX_CODE_LENGTH:
        raise ApiError(400, f"序號最多 {MAX_CODE_LENGTH} 個字。")
    return code


def clean_note(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "備註格式不正確。")
    note = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "  ").strip()
    if any((ord(ch) < 32 and ch != "\n") or ord(ch) == 127 for ch in note):
        raise ApiError(400, "備註包含不允許的控制字元。")
    note = re.sub(r"\n{3,}", "\n\n", note)
    if len(note) > MAX_NOTE_LENGTH:
        raise ApiError(400, f"備註最多 {MAX_NOTE_LENGTH} 個字。")
    return note


def clean_kind(value: Any) -> str:
    if value not in ("single", "multi"):
        raise ApiError(400, "請選擇序號的使用方式。")
    return value


def clean_category(value: Any) -> str:
    if value is None or value == "":
        return "standard"
    if not isinstance(value, str) or value not in CODE_CATEGORIES:
        raise ApiError(400, "請選擇有效的序號類型。")
    return value


def clean_source(value: Any, category: str) -> str:
    # 一般序號不需要來源；即使送了也忽略，避免舊前端或誤送造成雜資料。
    if category == "standard" or value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, "來源／合作品牌格式不正確。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ApiError(400, "來源／合作品牌不可包含換行或控制字元。")
    source = re.sub(r"[ \u3000]+", " ", value).strip()
    if len(source) > MAX_SOURCE_LENGTH:
        raise ApiError(400, f"來源／合作品牌最多 {MAX_SOURCE_LENGTH} 個字。")
    return source


def parse_invite_link(raw: Any) -> tuple[str, str, str, str]:
    """只解析官方活動連結，重新組出標準網址；回傳 (kind, invite_code, download_code, url)。"""
    if not isinstance(raw, str):
        raise ApiError(400, "請貼上邀請連結。")
    text = raw.strip()
    if not text:
        raise ApiError(400, "請貼上邀請連結。")
    if len(text) > 600:
        raise ApiError(400, "連結太長了，請只貼上活動頁的邀請連結。")

    match = INVITE_URL_PATTERN.search(text.replace("&amp;", "&"))
    if not match:
        raise ApiError(400, "找不到連結，請貼上完整的 https:// 邀請連結。")
    url = match.group(0).rstrip(".,;:!?)]}，。；：！？）】」』")
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower().rstrip(".")
    if parts.scheme.lower() not in ("http", "https") or host != INVITE_HOST:
        raise ApiError(400, "只接受《藍色星原：旅謠》官方活動網站（azurpromilia.jimi-global.com）的邀請連結。")
    if parts.path not in ("", "/", "/m", "/m/"):
        raise ApiError(400, "這看起來不是活動首頁的邀請連結，請在活動頁按「立即邀請」複製連結。")

    query = urllib.parse.parse_qs(parts.query)

    def first_value(name: str) -> str:
        values = query.get(name) or []
        return values[0].strip().upper() if values else ""

    invite_code = first_value("inviteCode")
    download_code = first_value("downloadInviteCode")
    if not INVITE_CODE_PATTERN.fullmatch(invite_code):
        raise ApiError(400, "連結裡找不到有效的邀請碼 inviteCode（應為 8 碼英文數字）。")

    kind = "activity"
    if download_code:
        if not INVITE_CODE_PATTERN.fullmatch(download_code):
            raise ApiError(400, "連結裡的下載邀請碼 downloadInviteCode 格式不正確（應為 8 碼英文數字）。")
        if download_code == invite_code:
            raise ApiError(400, "下載邀請碼不可與邀請碼相同，請重新從活動頁複製連結。")
        kind = "download"

    if kind == "download":
        canonical = (
            f"https://{INVITE_HOST}/?inviteCode={invite_code}"
            f"&downloadInviteCode={download_code}#explore"
        )
    else:
        canonical = f"https://{INVITE_HOST}/?inviteCode={invite_code}#explore"
    return kind, invite_code, download_code, canonical


def clean_invite_text(value: Any, field: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ApiError(400, f"{field}格式不正確。")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ApiError(400, f"{field}不可包含換行或控制字元。")
    text = re.sub(r"[ \u3000]+", " ", value).strip()
    if len(text) > max_len:
        raise ApiError(400, f"{field}最多 {max_len} 個字。")
    return text


def clean_invite_slots(value: Any, kind: str, event: dict[str, Any]) -> int:
    if isinstance(value, bool):
        raise ApiError(400, "需要助力次數格式不正確。")
    if isinstance(value, int):
        slots = value
    elif isinstance(value, str) and value.strip().isdigit():
        slots = int(value.strip())
    else:
        raise ApiError(400, "需要助力次數格式不正確。")
    max_slots = int(event["activity_slots_max"] if kind == "activity" else event["download_slots_max"])
    if slots < 1 or slots > max_slots:
        raise ApiError(400, f"需要助力次數需介於 1 到 {max_slots} 次。")
    return slots


def public_invite_event(event: dict[str, Any], now: int) -> dict[str, Any]:
    ends_at = int(event["ends_at"])
    return {
        "key": event["key"],
        "game": event["game"],
        "title": event["title"],
        "event_url": event["event_url"],
        "ends_at": ends_at,
        "ended": now >= ends_at,
        "activity_slots_max": int(event["activity_slots_max"]),
        "download_slots_max": int(event["download_slots_max"]),
        "helper_activity_limit": int(event["helper_activity_limit"]),
        "helper_download_limit": int(event["helper_download_limit"]),
        "nickname_max": int(event["nickname_max"]),
        "note_max": int(event["note_max"]),
    }


def parse_token_header(raw: str | None) -> dict[str, str]:
    """前端把 {id: token} 以 encodeURIComponent(JSON.stringify(...)) 放在標頭。"""
    if not raw:
        return {}
    if len(raw) > 32_768:
        raise ApiError(400, "憑證標頭過長。")
    try:
        decoded = urllib.parse.unquote(raw)
        data = json.loads(decoded)
    except (ValueError, json.JSONDecodeError):
        raise ApiError(400, "憑證標頭格式不正確。") from None
    if not isinstance(data, dict):
        raise ApiError(400, "憑證標頭格式不正確。")
    tokens: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(key, str) and isinstance(value, str) and len(key) <= 64 and len(value) <= 256:
            tokens[key] = value
    return tokens


# ---------------------------------------------------------------------------
# 資料庫
# ---------------------------------------------------------------------------


def normalize_expired_claims(conn: sqlite3.Connection, now: int) -> None:
    conn.execute(
        """
        UPDATE codes
           SET status = 'available',
               claimed_at = NULL,
               claim_expires_at = NULL,
               claim_token_hash = NULL
         WHERE status = 'claimed'
           AND (claim_expires_at IS NULL OR claim_expires_at <= ?)
        """,
        (now,),
    )


def serialize_code(
    row: sqlite3.Row,
    now: int,
    claim_tokens: dict[str, str] | None = None,
    owner_tokens: dict[str, str] | None = None,
) -> dict[str, Any]:
    claim_tokens = claim_tokens or {}
    owner_tokens = owner_tokens or {}
    code_id = row["id"]
    status = row["status"]
    kind = row["kind"]

    claimed_by_me = bool(
        status == "claimed"
        and safe_compare(str(claim_tokens.get(code_id, "")), row["claim_token_hash"])
    )
    owned_by_me = safe_compare(str(owner_tokens.get(code_id, "")), row["owner_token_hash"])

    # 序號只有在以下情況才會離開伺服器：
    #   1. 多人可用的序號（本來就公開）
    #   2. 一次性序號且正由「你」領取中
    # 其他情況（可用但未領取、別人領取中、已使用）一律不回傳。
    visible_code: str | None = None
    if status != "used" and (kind == "multi" or claimed_by_me):
        visible_code = row["code"]

    remaining_seconds: int | None = None
    if status == "claimed" and row["claim_expires_at"] is not None:
        remaining_seconds = max(0, (int(row["claim_expires_at"]) - now + 999) // 1000)

    return {
        "id": code_id,
        "game": row["game"],
        "kind": kind,
        "category": row["category"] if row["category"] in CODE_CATEGORIES else "standard",
        "source": row["source"] if row["source"] else "",
        "note": row["note"],
        "status": status,
        "code": visible_code,
        "created_at": int(row["created_at"]),
        "used_at": int(row["used_at"]) if row["used_at"] is not None else None,
        "claimed_at": int(row["claimed_at"]) if row["claimed_at"] is not None else None,
        "claim_expires_at": int(row["claim_expires_at"]) if row["claim_expires_at"] is not None else None,
        "remaining_seconds": remaining_seconds,
        "claimed_by_me": claimed_by_me,
        "owned_by_me": owned_by_me,
    }


class Store:
    def __init__(
        self,
        db_path: str | os.PathLike[str],
        claim_ttl: int = CLAIM_TTL_SECONDS,
        invite_event: dict[str, Any] | None = None,
    ) -> None:
        self.db_path = str(db_path)
        self.claim_ttl = max(1, int(claim_ttl))
        if invite_event is None:
            self.invite_event = dict(INVITE_EVENTS[DEFAULT_INVITE_EVENT_KEY])
        else:
            self.invite_event = dict(invite_event)
            self.invite_event.setdefault("key", DEFAULT_INVITE_EVENT_KEY)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        conn = self.connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            # 舊版資料庫沒有 category / source 欄位：就地補上，舊資料自動視為一般序號。
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(codes)")}
            if "category" not in columns:
                conn.execute(
                    "ALTER TABLE codes ADD COLUMN category TEXT NOT NULL DEFAULT 'standard'"
                )
            if "source" not in columns:
                conn.execute("ALTER TABLE codes ADD COLUMN source TEXT NOT NULL DEFAULT ''")
        finally:
            conn.close()

    @contextmanager
    def write(self):
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    # -- 查詢 ---------------------------------------------------------------

    def list_codes(
        self,
        claim_tokens: dict[str, str],
        owner_tokens: dict[str, str],
    ) -> tuple[list[dict[str, Any]], int]:
        with self.write() as conn:
            now = now_ms()
            normalize_expired_claims(conn, now)
            rows = conn.execute("SELECT * FROM codes ORDER BY created_at DESC, id DESC").fetchall()
        return [serialize_code(row, now, claim_tokens, owner_tokens) for row in rows], now

    # -- 建立 ---------------------------------------------------------------

    def create_code(
        self,
        game: str,
        code: str,
        kind: str,
        note: str,
        owner_tokens: dict[str, str],
        category: str = "standard",
        source: str = "",
    ) -> tuple[dict[str, Any], str, int]:
        now = now_ms()
        code_id = secrets.token_hex(6)
        owner_token = secrets.token_urlsafe(24)
        code_hash = sha256_text(normalize_code(code))

        with self.write() as conn:
            normalize_expired_claims(conn, now)
            try:
                conn.execute(
                    """
                    INSERT INTO codes (
                        id, game, code, kind, category, source, note, status, created_at,
                        owner_token_hash, code_hash
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'available', ?, ?, ?)
                    """,
                    (
                        code_id,
                        game,
                        code,
                        kind,
                        category,
                        source,
                        note,
                        now,
                        sha256_text(owner_token),
                        code_hash,
                    ),
                )
            except sqlite3.IntegrityError:
                existing = conn.execute(
                    "SELECT status FROM codes WHERE code_hash = ?", (code_hash,)
                ).fetchone()
                raise ApiError(409, self._duplicate_message(existing)) from None
            row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()

        tokens = dict(owner_tokens)
        tokens[code_id] = owner_token
        card = serialize_code(row, now, {}, tokens)
        return card, owner_token, now

    @staticmethod
    def _duplicate_message(existing: sqlite3.Row | None) -> str:
        if existing is None:
            return "這個序號已經在清單上了，不用重複張貼。"
        status = existing["status"]
        if status == "used":
            return "這個序號已經分享過，而且已被使用。"
        if status == "claimed":
            return "這個序號已經在清單上，而且有人正在領取中。"
        return "這個序號已經在清單上，不用重複張貼。"

    # -- 領取 / 放回 / 標記已使用 -------------------------------------------

    def claim_code(
        self,
        code_id: str,
        claim_tokens: dict[str, str],
        owner_tokens: dict[str, str],
    ) -> tuple[dict[str, Any], str, int]:
        claim_token = secrets.token_urlsafe(24)
        claim_hash = sha256_text(claim_token)
        with self.write() as conn:
            now = now_ms()
            normalize_expired_claims(conn, now)
            row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()
            if row is None:
                raise ApiError(404, "找不到這組序號，可能已被分享者刪除。")
            if row["kind"] != "single":
                raise ApiError(400, "多人可用的序號不需要領取，直接複製就能使用。")
            if row["status"] == "used":
                raise ApiError(409, "這個序號已經被使用了，看看其他序號吧。")
            if row["status"] != "available":
                raise ApiError(409, "手腳慢了一步，有人正在領取這組序號。")

            expires_at = now + self.claim_ttl * 1000
            cursor = conn.execute(
                """
                UPDATE codes
                   SET status = 'claimed',
                       claimed_at = ?,
                       claim_expires_at = ?,
                       claim_token_hash = ?
                 WHERE id = ? AND status = 'available'
                """,
                (now, expires_at, claim_hash, code_id),
            )
            if cursor.rowcount != 1:
                raise ApiError(409, "手腳慢了一步，有人正在領取這組序號。")
            updated = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()

        tokens = dict(claim_tokens)
        tokens[code_id] = claim_token
        card = serialize_code(updated, now, tokens, owner_tokens)
        return card, claim_token, now

    def release_code(
        self,
        code_id: str,
        claim_token: str,
        claim_tokens: dict[str, str],
        owner_tokens: dict[str, str],
    ) -> tuple[dict[str, Any], int]:
        with self.write() as conn:
            now = now_ms()
            normalize_expired_claims(conn, now)
            row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()
            if row is None:
                raise ApiError(404, "找不到這組序號，可能已被分享者刪除。")
            if row["kind"] != "single":
                raise ApiError(400, "多人可用的序號不需要領取或放回。")
            if row["status"] == "used":
                raise ApiError(409, "這組序號已經標記為已使用，無法放回。")
            if row["status"] == "available":
                # 已經過期或已放回，重複點擊時視為成功。
                return serialize_code(row, now, claim_tokens, owner_tokens), now
            if row["status"] != "claimed" or not safe_compare(claim_token, row["claim_token_hash"]):
                raise ApiError(409, "保留時間已過，這組序號已不是由你領取。")

            cursor = conn.execute(
                """
                UPDATE codes
                   SET status = 'available',
                       claimed_at = NULL,
                       claim_expires_at = NULL,
                       claim_token_hash = NULL
                 WHERE id = ? AND status = 'claimed' AND claim_token_hash = ?
                """,
                (code_id, row["claim_token_hash"]),
            )
            if cursor.rowcount != 1:
                raise ApiError(409, "這組序號的狀態已經改變，請重新整理後再試。")
            updated = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()

        return serialize_code(updated, now, claim_tokens, owner_tokens), now

    def mark_used(
        self,
        code_id: str,
        claim_token: str,
        claim_tokens: dict[str, str],
        owner_tokens: dict[str, str],
    ) -> tuple[dict[str, Any], int]:
        with self.write() as conn:
            now = now_ms()
            normalize_expired_claims(conn, now)
            row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()
            if row is None:
                raise ApiError(404, "找不到這組序號，可能已被分享者刪除。")
            if row["kind"] != "single":
                raise ApiError(400, "多人可用的序號不會被標記為已使用。")
            if row["status"] == "used":
                return serialize_code(row, now, claim_tokens, owner_tokens), now
            if row["status"] == "claimed":
                if not claim_token:
                    raise ApiError(409, "這組序號目前有人正在領取中，請等保留時間結束後再試。")
                if not safe_compare(claim_token, row["claim_token_hash"]):
                    raise ApiError(409, "這組序號目前由其他人領取中，無法標記為已使用。")

            conn.execute(
                """
                UPDATE codes
                   SET status = 'used',
                       used_at = ?,
                       code = '',
                       claimed_at = NULL,
                       claim_expires_at = NULL,
                       claim_token_hash = NULL
                 WHERE id = ?
                """,
                (now, code_id),
            )
            updated = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()

        return serialize_code(updated, now, claim_tokens, owner_tokens), now

    # -- 刪除 ---------------------------------------------------------------

    def delete_code(self, code_id: str, owner_token: str) -> int:
        with self.write() as conn:
            row = conn.execute("SELECT * FROM codes WHERE id = ?", (code_id,)).fetchone()
            if row is None:
                raise ApiError(404, "找不到這則分享，可能已經被刪除。")
            if not safe_compare(owner_token, row["owner_token_hash"]):
                raise ApiError(403, "只有原本分享這組序號的人可以刪除它。")
            conn.execute("DELETE FROM codes WHERE id = ?", (code_id,))
            return now_ms()

    # -- 邀請連結互點 -------------------------------------------------------

    def _serialize_invite(self, row: sqlite3.Row, helper_hash: str) -> dict[str, Any]:
        invite_code = row["invite_code"]
        download_code = row["download_code"]
        kind = row["kind"]
        if kind == "download":
            url = (
                f"https://{INVITE_HOST}/?inviteCode={invite_code}"
                f"&downloadInviteCode={download_code}#explore"
            )
        else:
            url = f"https://{INVITE_HOST}/?inviteCode={invite_code}#explore"

        slots_total = int(row["slots_total"])
        slots_filled = int(row["slots_filled"])
        remaining = max(0, slots_total - slots_filled)
        return {
            "id": row["id"],
            "kind": kind,
            "invite_code": invite_code,
            "download_code": download_code or None,
            "url": url,
            "nickname": row["nickname"],
            "note": row["note"],
            "slots_total": slots_total,
            "slots_filled": slots_filled,
            "slots_remaining": remaining,
            "status": "full" if remaining == 0 else "open",
            "created_at": int(row["created_at"]),
            "owned_by_me": hmac.compare_digest(str(row["owner_token_hash"]), helper_hash),
            "helped_by_me": bool(row["helped_by_me"]),
        }

    def list_invites(self, helper_hash: str) -> dict[str, Any]:
        event = self.invite_event
        event_key = event["key"]
        now = now_ms()
        conn = self.connect()
        try:
            rows = conn.execute(
                """
                SELECT i.*,
                       EXISTS(
                           SELECT 1 FROM invite_helps h
                            WHERE h.invite_id = i.id AND h.helper_hash = ?
                       ) AS helped_by_me
                  FROM invites i
                 WHERE i.event_key = ?
                 ORDER BY (i.slots_filled >= i.slots_total) ASC, i.created_at DESC, i.id DESC
                """,
                (helper_hash, event_key),
            ).fetchall()
            usage = conn.execute(
                "SELECT activity_used, download_used FROM invite_helper_usage WHERE event_key = ? AND helper_hash = ?",
                (event_key, helper_hash),
            ).fetchone()
        finally:
            conn.close()

        activity_used = int(usage["activity_used"]) if usage else 0
        download_used = int(usage["download_used"]) if usage else 0
        activity_limit = int(event["helper_activity_limit"])
        download_limit = int(event["helper_download_limit"])
        return {
            "invites": [self._serialize_invite(row, helper_hash) for row in rows],
            "event": public_invite_event(event, now),
            "helper": {
                "activity_used": activity_used,
                "activity_limit": activity_limit,
                "activity_remaining": max(0, activity_limit - activity_used),
                "download_used": download_used,
                "download_limit": download_limit,
                "download_remaining": max(0, download_limit - download_used),
            },
            "server_now": now,
        }

    def create_invite(
        self,
        raw_link: Any,
        nickname: Any,
        note: Any,
        slots: Any,
        helper_hash: str,
    ) -> tuple[dict[str, Any], int]:
        kind, invite_code, download_code, _canonical_url = parse_invite_link(raw_link)
        event = self.invite_event
        event_key = event["key"]
        nickname_clean = clean_invite_text(nickname, "稱呼", int(event["nickname_max"]))
        note_clean = clean_invite_text(note, "留言", int(event["note_max"]))
        slots_total = clean_invite_slots(slots, kind, event)

        if now_ms() >= int(event["ends_at"]):
            raise ApiError(410, "活動已結束，無法再張貼邀請連結。")

        invite_id = secrets.token_hex(6)
        with self.write() as conn:
            now = now_ms()
            if now >= int(event["ends_at"]):
                raise ApiError(410, "活動已結束，無法再張貼邀請連結。")
            try:
                conn.execute(
                    """
                    INSERT INTO invites (
                        id, event_key, kind, invite_code, download_code,
                        nickname, note, slots_total, slots_filled,
                        owner_token_hash, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        invite_id,
                        event_key,
                        kind,
                        invite_code,
                        download_code,
                        nickname_clean,
                        note_clean,
                        slots_total,
                        helper_hash,
                        now,
                        now,
                    ),
                )
            except sqlite3.IntegrityError:
                raise ApiError(409, "這個邀請連結已經在互點清單上了，請直接使用原本的貼文。") from None
            row = conn.execute(
                "SELECT i.*, 0 AS helped_by_me FROM invites i WHERE i.id = ?", (invite_id,)
            ).fetchone()

        return self._serialize_invite(row, helper_hash), now

    def help_invite(self, invite_id: str, helper_hash: str) -> tuple[str, bool]:
        """回報已助力；下載助力會同時計入活動額度，並自動協助同一邀請碼的活動助力貼文。"""
        bonus_applied = False
        event = self.invite_event
        event_key = event["key"]

        with self.write() as conn:
            now = now_ms()
            if now >= int(event["ends_at"]):
                raise ApiError(410, "活動已結束，無法再回報助力。")

            row = conn.execute(
                "SELECT * FROM invites WHERE id = ? AND event_key = ?", (invite_id, event_key)
            ).fetchone()
            if row is None:
                raise ApiError(404, "找不到這則邀請，可能已被刪除。")
            if hmac.compare_digest(str(row["owner_token_hash"]), helper_hash):
                raise ApiError(400, "不能幫自己張貼的邀請助力，請分享給其他玩家。")
            if int(row["slots_filled"]) >= int(row["slots_total"]):
                raise ApiError(409, "這個邀請已經額滿了，謝謝你的熱心。")
            if conn.execute(
                "SELECT 1 FROM invite_helps WHERE invite_id = ? AND helper_hash = ?",
                (invite_id, helper_hash),
            ).fetchone() is not None:
                raise ApiError(409, "你已經回報過這則邀請了，不需要重複回報。")

            usage = conn.execute(
                "SELECT activity_used, download_used FROM invite_helper_usage WHERE event_key = ? AND helper_hash = ?",
                (event_key, helper_hash),
            ).fetchone()
            activity_used = int(usage["activity_used"]) if usage else 0
            download_used = int(usage["download_used"]) if usage else 0
            activity_limit = int(event["helper_activity_limit"])
            download_limit = int(event["helper_download_limit"])
            kind = row["kind"]

            if kind == "activity":
                if activity_used >= activity_limit:
                    raise ApiError(409, f"你的活動助力次數已用完（{activity_limit}/{activity_limit}）。")
            else:
                if download_used >= download_limit:
                    raise ApiError(
                        409,
                        f"你的下載助力次數已用完（每位玩家只能幫 {download_limit} 人下載）。",
                    )
                if activity_used >= activity_limit:
                    raise ApiError(
                        409,
                        f"你的活動助力次數已用完（{activity_limit}/{activity_limit}）；下載助力也會計入活動助力。",
                    )

            cursor = conn.execute(
                """
                UPDATE invites
                   SET slots_filled = slots_filled + 1, updated_at = ?
                 WHERE id = ? AND slots_filled < slots_total
                """,
                (now, invite_id),
            )
            if cursor.rowcount != 1:
                raise ApiError(409, "這個邀請已經額滿了，謝謝你的熱心。")
            conn.execute(
                "INSERT INTO invite_helps (invite_id, helper_hash, kind, created_at) VALUES (?, ?, ?, ?)",
                (invite_id, helper_hash, kind, now),
            )
            conn.execute(
                """
                INSERT INTO invite_helper_usage (event_key, helper_hash, activity_used, download_used)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(event_key, helper_hash) DO UPDATE SET
                    activity_used = activity_used + excluded.activity_used,
                    download_used = download_used + excluded.download_used
                """,
                (event_key, helper_hash, 1, 1 if kind == "download" else 0),
            )

            if kind == "download":
                # 官方規則：好友透過下載邀請完成下載，同時計入對方的活動助力。
                bonus = conn.execute(
                    """
                    SELECT i.* FROM invites i
                     WHERE i.event_key = ? AND i.kind = 'activity'
                       AND i.invite_code = ? AND i.owner_token_hash = ?
                       AND i.slots_filled < i.slots_total
                       AND NOT EXISTS (
                           SELECT 1 FROM invite_helps h
                            WHERE h.invite_id = i.id AND h.helper_hash = ?
                       )
                     ORDER BY i.created_at ASC
                     LIMIT 1
                    """,
                    (event_key, row["invite_code"], row["owner_token_hash"], helper_hash),
                ).fetchone()
                if bonus is not None:
                    bonus_cursor = conn.execute(
                        """
                        UPDATE invites
                           SET slots_filled = slots_filled + 1, updated_at = ?
                         WHERE id = ? AND slots_filled < slots_total
                        """,
                        (now, bonus["id"]),
                    )
                    if bonus_cursor.rowcount == 1:
                        conn.execute(
                            "INSERT INTO invite_helps (invite_id, helper_hash, kind, created_at) VALUES (?, ?, 'activity', ?)",
                            (bonus["id"], helper_hash, now),
                        )
                        bonus_applied = True

        return invite_id, bonus_applied

    def delete_invite(self, invite_id: str, helper_hash: str) -> None:
        with self.write() as conn:
            row = conn.execute("SELECT * FROM invites WHERE id = ?", (invite_id,)).fetchone()
            if row is None:
                raise ApiError(404, "找不到這則邀請，可能已被刪除。")
            if not hmac.compare_digest(str(row["owner_token_hash"]), helper_hash):
                raise ApiError(403, "只能刪除自己張貼的邀請。")
            conn.execute("DELETE FROM invites WHERE id = ?", (invite_id,))


# ---------------------------------------------------------------------------
# HTTP 伺服器
# ---------------------------------------------------------------------------


class CodeBoardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    store: Store
    quiet: bool = False


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "CodeBoard/1.0"
    sys_version = ""

    server: CodeBoardServer

    # -- 基礎回應 -----------------------------------------------------------

    def version_string(self) -> str:  # 不透露 Python 版本
        return self.server_version

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        if getattr(self.server, "quiet", False):
            return
        # 輪詢與靜態檔案不洗版，只記錄變更操作與錯誤。
        if self.command in ("GET", "HEAD") and str(code) in ("200", "304"):
            return
        stamp = time.strftime("%H:%M:%S")
        sys.stderr.write(f"[{stamp}] {self.command} {self.path} -> {code}\n")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        stamp = time.strftime("%H:%M:%S")
        sys.stderr.write(f"[{stamp}] {self.address_string()} {format % args}\n")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status >= 400:
            # 錯誤發生時不重用連線，避免未讀完的請求內容影響下一個請求。
            self.close_connection = True
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json(self) -> dict[str, Any]:
        length_header = self.headers.get("Content-Length")
        if not length_header:
            return {}
        try:
            length = int(length_header)
        except ValueError:
            raise ApiError(400, "Content-Length 不正確。") from None
        if length < 0:
            raise ApiError(400, "Content-Length 不正確。")
        if length > MAX_BODY_BYTES:
            raise ApiError(413, "請求內容過大。")
        raw = self.rfile.read(length) if length else b""
        if not raw:
            return {}
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type and content_type != "application/json":
            raise ApiError(415, "請求格式必須是 JSON。")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "請求內容不是有效的 JSON。") from None
        if not isinstance(data, dict):
            raise ApiError(400, "請求內容格式不正確。")
        return data

    # -- 分派 ---------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch("PUT")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._dispatch("OPTIONS")

    def _dispatch(self, method: str) -> None:
        try:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path.startswith("/api/"):
                self._handle_api(method, parsed.path)
            else:
                self._handle_static(method, parsed.path)
        except ApiError as exc:
            self._send_json(exc.status, {"error": exc.message, "server_now": now_ms()})
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception:  # pragma: no cover - 防禦性記錄
            traceback.print_exc()
            try:
                self._send_json(500, {"error": "伺服器發生未預期的錯誤，請稍後再試。", "server_now": now_ms()})
            except OSError:
                pass

    # -- 靜態檔案 -----------------------------------------------------------

    def _handle_static(self, method: str, raw_path: str) -> None:
        if method not in ("GET", "HEAD"):
            self._send_json(405, {"error": "不支援這個請求方法。", "server_now": now_ms()})
            return
        path = urllib.parse.unquote(raw_path)
        route = STATIC_ROUTES.get(path)
        if route is None:
            body = "<!doctype html><meta charset='utf-8'><title>404</title><p>找不到頁面。</p>".encode("utf-8")
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for key, value in SECURITY_HEADERS.items():
                self.send_header(key, value)
            self.end_headers()
            if method != "HEAD":
                self.wfile.write(body)
            return

        filename, content_type = route
        file_path = STATIC_DIR / filename
        try:
            body = file_path.read_bytes()
        except OSError:
            raise ApiError(404, "找不到檔案。") from None

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # 圖片可以快取一天；HTML／CSS／JS／JSON 每次重新驗證，方便更新兌換碼與版本資料。
        cache_control = (
            "public, max-age=86400"
            if content_type.startswith("image/") and filename != "favicon.svg"
            else "no-cache"
        )
        self.send_header("Cache-Control", cache_control)
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(body)

    # -- 邀請連結互點 API ----------------------------------------------------

    def _client_hash(self) -> str:
        token = (self.headers.get("X-Client-Token") or "").strip()
        if not CLIENT_TOKEN_PATTERN.fullmatch(token):
            raise ApiError(400, "缺少或無效的瀏覽器識別碼，請重新整理頁面後再試。")
        return sha256_text(token)

    def _handle_invites_api(self, method: str, path: str, store: Store) -> None:
        server_now = now_ms

        if path == "/api/invites":
            if method == "GET":
                helper_hash = self._client_hash()
                self._send_json(200, store.list_invites(helper_hash))
                return
            if method == "POST":
                helper_hash = self._client_hash()
                data = self._read_json()
                invite, _ = store.create_invite(
                    raw_link=data.get("link"),
                    nickname=data.get("nickname"),
                    note=data.get("note"),
                    slots=data.get("slots"),
                    helper_hash=helper_hash,
                )
                state = store.list_invites(helper_hash)
                self._send_json(201, {"invite": invite, "state": state})
                return
            self._send_json(405, {"error": "不支援這個請求方法。", "server_now": server_now()})
            return

        help_match = re.fullmatch(r"/api/invites/([0-9a-f]{12})/help", path)
        if help_match:
            if method != "POST":
                self._send_json(405, {"error": "不支援這個請求方法。", "server_now": server_now()})
                return
            helper_hash = self._client_hash()
            self._read_json()
            applied_id, bonus_applied = store.help_invite(help_match.group(1), helper_hash)
            state = store.list_invites(helper_hash)
            self._send_json(
                200,
                {
                    "ok": True,
                    "applied_invite_id": applied_id,
                    "bonus_activity_applied": bonus_applied,
                    "state": state,
                },
            )
            return

        item_match = re.fullmatch(r"/api/invites/([0-9a-f]{12})", path)
        if item_match:
            if method != "DELETE":
                self._send_json(405, {"error": "不支援這個請求方法。", "server_now": server_now()})
                return
            helper_hash = self._client_hash()
            store.delete_invite(item_match.group(1), helper_hash)
            state = store.list_invites(helper_hash)
            self._send_json(200, {"ok": True, "state": state})
            return

        raise ApiError(404, "找不到這個 API 路徑。")

    # -- API ----------------------------------------------------------------

    def _handle_api(self, method: str, path: str) -> None:
        store = self.server.store
        now = now_ms

        if path == "/api/featured":
            if method != "GET":
                self._send_json(405, {"error": "不支援這個請求方法。", "server_now": now()})
                return
            self._send_json(200, load_featured_payload())
            return

        if path == "/api/invites" or path.startswith("/api/invites/"):
            self._handle_invites_api(method, path, store)
            return

        if path == "/api/codes":
            if method == "GET":
                claim_tokens = parse_token_header(self.headers.get("X-Claim-Tokens"))
                owner_tokens = parse_token_header(self.headers.get("X-Owner-Tokens"))
                cards, server_now = store.list_codes(claim_tokens, owner_tokens)
                self._send_json(200, {"codes": cards, "server_now": server_now})
                return
            if method == "POST":
                data = self._read_json()
                claim_tokens = parse_token_header(self.headers.get("X-Claim-Tokens"))
                owner_tokens = parse_token_header(self.headers.get("X-Owner-Tokens"))
                category = clean_category(data.get("category"))
                card, owner_token, server_now = store.create_code(
                    game=clean_game(data.get("game")),
                    code=clean_code(data.get("code")),
                    kind=clean_kind(data.get("kind")),
                    note=clean_note(data.get("note")),
                    owner_tokens=owner_tokens,
                    category=category,
                    source=clean_source(data.get("source"), category),
                )
                self._send_json(
                    201,
                    {"code": card, "owner_token": owner_token, "server_now": server_now},
                )
                return
            self._send_json(405, {"error": "不支援這個請求方法。", "server_now": now()})
            return

        action_match = re.fullmatch(r"/api/codes/([0-9a-f]{12})/(claim|release|use)", path)
        if action_match:
            if method != "POST":
                self._send_json(405, {"error": "不支援這個請求方法。", "server_now": now()})
                return
            code_id, action = action_match.groups()
            data = self._read_json()
            claim_tokens = parse_token_header(self.headers.get("X-Claim-Tokens"))
            owner_tokens = parse_token_header(self.headers.get("X-Owner-Tokens"))

            if action == "claim":
                card, claim_token, server_now = store.claim_code(code_id, claim_tokens, owner_tokens)
                self._send_json(
                    200,
                    {"code": card, "claim_token": claim_token, "server_now": server_now},
                )
                return

            token = data.get("claim_token")
            if token is not None and not isinstance(token, str):
                raise ApiError(400, "領取憑證格式不正確。")
            token = token or ""

            if action == "release":
                card, server_now = store.release_code(code_id, token, claim_tokens, owner_tokens)
                self._send_json(200, {"code": card, "server_now": server_now})
                return

            card, server_now = store.mark_used(code_id, token, claim_tokens, owner_tokens)
            self._send_json(200, {"code": card, "server_now": server_now})
            return

        item_match = re.fullmatch(r"/api/codes/([0-9a-f]{12})", path)
        if item_match:
            if method != "DELETE":
                self._send_json(405, {"error": "不支援這個請求方法。", "server_now": now()})
                return
            owner_token = self.headers.get("X-Owner-Token") or ""
            server_now = store.delete_code(item_match.group(1), owner_token)
            self._send_json(200, {"ok": True, "server_now": server_now})
            return

        raise ApiError(404, "找不到這個 API 路徑。")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    db_path: str | os.PathLike[str] | None = None,
    claim_ttl: int = CLAIM_TTL_SECONDS,
    quiet: bool = False,
    invite_event: dict[str, Any] | None = None,
) -> CodeBoardServer:
    store = Store(db_path or DEFAULT_DB_PATH, claim_ttl=claim_ttl, invite_event=invite_event)
    server = CodeBoardServer((host, port), Handler)
    server.store = store
    server.quiet = quiet
    return server


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="序號小站：線上遊戲序號分享看板")
    parser.add_argument(
        "--host",
        default=os.environ.get("HOST", "127.0.0.1"),
        help="監聽位址（預設 127.0.0.1；要讓同網路的人連線可設 0.0.0.0）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PORT", "8000")),
        help="監聽連接埠（預設 8000）",
    )
    parser.add_argument(
        "--db",
        default=os.environ.get("CODEBOARD_DB", str(DEFAULT_DB_PATH)),
        help="SQLite 資料檔案路徑（預設 data/codes.db）",
    )
    parser.add_argument("--open", action="store_true", help="啟動後自動開啟瀏覽器")
    args = parser.parse_args(argv)

    try:
        server = create_server(args.host, args.port, args.db)
    except OSError as exc:
        print(f"無法啟動伺服器：{exc}", file=sys.stderr)
        print("如果連接埠被占用，可以改用：python server.py --port 8080", file=sys.stderr)
        return 1

    bound_host, bound_port = server.server_address[:2]
    display_host = "127.0.0.1" if bound_host in ("0.0.0.0", "::") else bound_host
    url = f"http://{display_host}:{bound_port}"

    print()
    print("  序號小站已啟動")
    print("  " + "-" * 38)
    print(f"  本機網址：{url}")
    if bound_host in ("0.0.0.0", "::"):
        print(f"  分享給同網路的人：http://<這台電腦的 IP>:{bound_port}")
    print(f"  資料檔案：{Path(args.db).resolve()}")
    print("  按 Ctrl+C 即可停止")
    print()

    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n已停止伺服器。")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
