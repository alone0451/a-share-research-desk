"""Resolve A-share code / Chinese name / pinyin abbreviation via Tencent Smartbox."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from .quant.universe import normalize

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
_URL = "https://smartbox.gtimg.cn/s3/?q={q}&t=all"


def _decode_hint(raw: str) -> list[dict]:
    m = re.search(r'v_hint="(.*)"', raw or "")
    if not m:
        return []
    try:
        payload = json.loads('"' + m.group(1).replace('"', '\\"') + '"')
    except Exception:  # noqa: BLE001
        payload = m.group(1)
    out = []
    for item in payload.split("^"):
        f = item.split("~")
        if len(f) < 5:
            continue
        market, code, name, pinyin, typ = f[0], f[1], f[2], f[3], f[4]
        if market not in ("sh", "sz", "bj") or not re.fullmatch(r"\d{6}", code):
            continue
        if "GP-A" not in typ and typ not in ("GP-A-KCB", "GP-A-CYB", "GP-A-BJ"):
            continue
        out.append({
            "symbol": f"{market}{code}", "code": code, "name": name,
            "pinyin": pinyin, "market": market, "type": typ,
        })
    return out


def search(raw: str, limit: int = 8) -> list[dict]:
    q = str(raw or "").strip()
    if not q:
        return []
    raw_q = q
    if re.fullmatch(r"(sh|sz|bj)?\d{6}", q, re.I):
        sym = normalize(q)
        # Query the bare six-digit code; prefixed codes often return no hint.
        q = sym[2:]
    try:
        url = _URL.format(q=urllib.parse.quote(q))
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": "https://gu.qq.com/"})
        raw_text = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", "ignore")
        items = _decode_hint(raw_text)
    except Exception:  # noqa: BLE001
        items = []
    if not items:
        # Local fallback: exact normalized symbol only.
        sym = normalize(raw_q)
        if re.fullmatch(r"(sh|sz|bj)\d{6}", sym):
            items = [{"symbol": sym, "code": sym[2:], "name": sym, "pinyin": "", "market": sym[:2], "type": ""}]
    return items[:max(1, min(20, limit))]


def resolve(raw: str) -> dict | None:
    items = search(raw, limit=1)
    return items[0] if items else None
