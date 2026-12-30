#!/usr/bin/env python3
"""檢查「最新兌換碼」資料是否新鮮、格式是否正確。

用法：
    python scripts/check_freshness.py
    python scripts/check_freshness.py --max-age-hours 72 --aging-hours 24
    python scripts/check_freshness.py --json

離開代碼：
    0  格式正確，且資料未超過 --max-age-hours
    1  格式錯誤、主視覺缺檔，或資料已超過 --max-age-hours（CI 會失敗並提醒更新）
    2  參數或檔案讀取錯誤

這個腳本只使用 Python 標準庫；GitHub Actions 範本在 scripts/github-actions-data-freshness.yml，
每天執行一次，資料過期時寄出失敗通知，避免網站長期停留在舊快照。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FILE = ROOT / "static" / "data" / "featured-games.json"
STATIC_DIR = ROOT / "static"
ID_PATTERN = re.compile(r"^[a-z0-9-]{1,40}$")
REDEEM_PARAM_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")


def is_https_url(value: Any) -> bool:
    """檢查是否為含主機名稱、無空白的 https:// 網址。"""
    if not isinstance(value, str) or not value.startswith("https://") or any(ch.isspace() for ch in value):
        return False
    parsed = urlparse(value)
    return parsed.scheme == "https" and bool(parsed.netloc)


def parse_iso(value: Any) -> datetime | None:
    """解析含時區的 ISO 8601 時間；不合格時回傳 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def check_featured_data(
    data: Any,
    now: datetime | None = None,
    *,
    max_age_hours: float = 72,
    aging_hours: float = 24,
    static_dir: Path | None = None,
    check_assets: bool = True,
) -> dict[str, Any]:
    """驗證 featured-games.json 並回傳報告（不直接印出）。"""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)

    errors: list[str] = []
    warnings: list[str] = []
    summary: dict[str, Any] = {
        "games": 0,
        "codes": 0,
        "active_codes": 0,
        "expired_codes": 0,
        "redeem_games": 0,
        "age_hours": None,
        "updated_at": None,
        "status": "unknown",
    }

    if not isinstance(data, dict):
        errors.append("最外層必須是 JSON 物件。")
        return {"ok": False, "errors": errors, "warnings": warnings, "summary": summary}

    updated_raw = data.get("updated_at")
    updated_at = parse_iso(updated_raw)
    summary["updated_at"] = updated_raw if isinstance(updated_raw, str) else None

    age_hours: float | None = None
    if updated_at is None:
        errors.append("updated_at 必須是含時區的 ISO 8601 時間，例如 2026-12-30T21:35:00+08:00。")
    else:
        age_hours = max(0.0, (current - updated_at).total_seconds() / 3600)
        summary["age_hours"] = round(age_hours, 2)
        if age_hours > max_age_hours:
            summary["status"] = "stale"
            errors.append(
                f"資料已 {age_hours:.1f} 小時未更新（最後更新 {updated_raw}），"
                f"超過上限 {max_age_hours:g} 小時；請重新查證兌換碼與版本並更新 featured-games.json。"
            )
        elif age_hours > aging_hours:
            summary["status"] = "aging"
            warnings.append(
                f"資料已 {age_hours:.1f} 小時未更新（最後更新 {updated_raw}），"
                f"超過提醒門檻 {aging_hours:g} 小時，建議盡快重新查證。"
            )
        else:
            summary["status"] = "fresh"

    for field in ("updated_label", "disclaimer"):
        if not isinstance(data.get(field), str) or not data[field].strip():
            errors.append(f"缺少 {field}。")

    games = data.get("games")
    if not isinstance(games, list) or not games:
        errors.append("games 必須是非空陣列。")
        games = []

    seen_ids: set[str] = set()
    seen_codes: dict[str, str] = {}
    summary["games"] = len(games)

    for index, game in enumerate(games):
        label = f"games[{index}]"
        if not isinstance(game, dict):
            errors.append(f"{label} 必須是物件。")
            continue

        game_id = game.get("id")
        if not isinstance(game_id, str) or not ID_PATTERN.fullmatch(game_id):
            errors.append(f"{label}.id 必須是小寫英數字與連字號（1～40 字元）。")
        elif game_id in seen_ids:
            errors.append(f"{label}.id 重複：{game_id}")
        else:
            seen_ids.add(game_id)
            label = f"{game_id}"

        name = game.get("name")
        if not isinstance(name, str) or not name.strip():
            errors.append(f"{label}：缺少遊戲名稱。")

        rank = game.get("rank")
        if isinstance(rank, bool) or not isinstance(rank, int) or not 1 <= rank <= 20:
            errors.append(f"{label}：rank 必須是 1～20 的整數（巴哈熱門看板名次）。")

        version = game.get("version")
        if not isinstance(version, str) or not version.strip():
            errors.append(f"{label}：缺少目前版本 version。")

        for field in ("official_url", "source_url"):
            if not is_https_url(game.get(field)):
                errors.append(f"{label}：{field} 必須是 https:// 網址。")

        redeem = game.get("redeem")
        redeem_valid = False
        if redeem is not None:
            if not isinstance(redeem, dict):
                errors.append(f"{label}：redeem 必須是物件。")
            else:
                if not is_https_url(redeem.get("url")):
                    errors.append(f"{label}：redeem.url 必須是 https:// 網址。")
                code_param = redeem.get("code_param")
                param_ok = True
                if code_param is not None and (
                    not isinstance(code_param, str) or not REDEEM_PARAM_PATTERN.fullmatch(code_param)
                ):
                    param_ok = False
                    errors.append(
                        f"{label}：redeem.code_param 必須是查詢參數名稱"
                        "（英文字母開頭，只含英數字、底線或連字號，最多 32 字元）。"
                    )
                redeem_label = redeem.get("label")
                label_ok = True
                if redeem_label is not None and (
                    not isinstance(redeem_label, str)
                    or not redeem_label.strip()
                    or len(redeem_label.strip()) > 20
                ):
                    label_ok = False
                    errors.append(f"{label}：redeem.label 必須是 1～20 字元的非空字串。")
                redeem_note = redeem.get("note")
                note_ok = True
                if redeem_note is not None and (
                    not isinstance(redeem_note, str) or len(redeem_note.strip()) > 100
                ):
                    note_ok = False
                    errors.append(f"{label}：redeem.note 必須是最多 100 字元的字串。")
                redeem_valid = is_https_url(redeem.get("url")) and param_ok and label_ok and note_ok
        if redeem_valid:
            summary["redeem_games"] += 1

        if check_assets and isinstance(game_id, str) and ID_PATTERN.fullmatch(game_id) and static_dir:
            asset = static_dir / "assets" / "games" / f"{game_id}.webp"
            if not asset.is_file():
                errors.append(f"{label}：找不到主視覺檔案 {asset.relative_to(static_dir).as_posix()}。")

        codes = game.get("codes")
        if not isinstance(codes, list) or not codes:
            errors.append(f"{label}：codes 必須是非空陣列。")
            continue

        active_in_game = 0
        for code_index, item in enumerate(codes):
            code_label = f"{label}.codes[{code_index}]"
            if not isinstance(item, dict):
                errors.append(f"{code_label} 必須是物件。")
                continue

            code = item.get("code")
            if not isinstance(code, str) or not code.strip():
                errors.append(f"{code_label}：缺少 code。")
            else:
                normalized = code.strip().upper()
                if normalized in seen_codes:
                    errors.append(f"{code_label}：兌換碼 {code} 與 {seen_codes[normalized]} 重複。")
                else:
                    seen_codes[normalized] = f"{label}（{code}）"
                summary["codes"] += 1

            for field in ("reward", "expiry_label"):
                if not isinstance(item.get(field), str) or not item[field].strip():
                    errors.append(f"{code_label}：缺少 {field}。")

            expires_raw = item.get("expires_at")
            expires_at = None
            if expires_raw is not None:
                expires_at = parse_iso(expires_raw)
                if expires_at is None:
                    errors.append(
                        f"{code_label}：expires_at 必須是含時區的 ISO 8601 時間或 null（目前為 {expires_raw!r}）。"
                    )

            added_raw = item.get("added_at")
            if added_raw is not None and parse_iso(added_raw) is None:
                errors.append(
                    f"{code_label}：added_at 必須是含時區的 ISO 8601 時間或 null（目前為 {added_raw!r}）。"
                )

            if expires_at is not None and expires_at <= current:
                summary["expired_codes"] += 1
                warnings.append(
                    f"{label}：兌換碼 {code} 已於 {expires_raw} 到期，仍在 featured-games.json 中；"
                    "前端會自動隱藏，建議更新資料時一併移除。"
                )
            else:
                active_in_game += 1

        summary["active_codes"] += active_in_game
        if active_in_game == 0 and codes:
            warnings.append(f"{label}：目前沒有任何未到期的兌換碼，精選卡片會自動隱藏。")

    summary["status"] = summary["status"] if updated_at is not None else "unknown"
    return {"ok": not errors, "errors": errors, "warnings": warnings, "summary": summary}


def format_report(report: dict[str, Any], max_age_hours: float) -> str:
    summary = report["summary"]
    lines: list[str] = []
    age = summary["age_hours"]
    age_text = f"{age:.1f} 小時前" if age is not None else "未知"
    lines.append(
        f"[INFO] 最後更新：{summary['updated_at'] or '未標示'}（{age_text}）；"
        f"{summary['games']} 款遊戲、{summary['codes']} 組代碼"
        f"（仍有效 {summary['active_codes']}、已到期 {summary['expired_codes']}）；"
        f"官網直兌 {summary.get('redeem_games', 0)} 款；"
        f"新鮮度狀態：{summary['status']}。"
    )
    for message in report["warnings"]:
        lines.append(f"[WARN] {message}")
    for message in report["errors"]:
        lines.append(f"[ERROR] {message}")
    if report["ok"]:
        lines.append(f"[OK] 資料格式正確，且未超過 {max_age_hours:g} 小時的新鮮度上限。")
    else:
        lines.append("[FAIL] 資料檢查未通過，請依上方訊息修正後再提交。")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    parser = argparse.ArgumentParser(description="檢查精選兌換碼資料的新鮮度與格式")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE, help="featured-games.json 路徑")
    parser.add_argument("--max-age-hours", type=float, default=72, help="資料超過幾小時即失敗（預設 72）")
    parser.add_argument("--aging-hours", type=float, default=24, help="超過幾小時開始警告（預設 24）")
    parser.add_argument("--now", default=None, help="覆寫目前時間（含時區的 ISO 8601，測試用）")
    parser.add_argument("--json", action="store_true", help="以 JSON 輸出報告")
    args = parser.parse_args(argv)

    if args.max_age_hours <= 0 or args.aging_hours < 0:
        print("[ERROR] --max-age-hours 必須大於 0，--aging-hours 不可小於 0。", file=sys.stderr)
        return 2

    now = datetime.now(timezone.utc)
    if args.now:
        parsed = parse_iso(args.now)
        if parsed is None:
            print("[ERROR] --now 必須是含時區的 ISO 8601 時間。", file=sys.stderr)
            return 2
        now = parsed

    try:
        data = json.loads(args.file.read_text(encoding="utf-8"))
    except OSError as exc:
        print(f"[ERROR] 無法讀取 {args.file}：{exc}", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"[ERROR] {args.file} 不是有效的 JSON：{exc}", file=sys.stderr)
        return 2

    report = check_featured_data(
        data,
        now,
        max_age_hours=args.max_age_hours,
        aging_hours=args.aging_hours,
        static_dir=STATIC_DIR,
    )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_report(report, args.max_age_hours))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
