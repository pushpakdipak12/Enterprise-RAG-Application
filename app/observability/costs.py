"""Model prices and the cost of one LLM call.

The price table is a JSON file (PRICES_PATH, default config/model_prices.json):

    {"currency": "USD", "inr_per_usd": 85.0,
     "models": {"groq/llama-3.3-70b-versatile": {"input_per_million": 0.59, "output_per_million": 0.79}, ...}}

A model is looked up as "<provider>/<model>", then "<provider>/*", then "<model>". A model that is
not in the table costs 0 and is reported as unpriced (so a missing price is visible, not hidden).
The file is read again when it changes, so prices can be edited while the app runs.
The prices shipped with the app are dated examples: check them against the providers' pages.
"""
from __future__ import annotations
import json, threading
from dataclasses import dataclass
from pathlib import Path

from ..config import settings

_LOCK = threading.Lock()
_CACHE: dict = {"path": None, "mtime": None, "table": None}
_EMPTY = {"currency": "USD", "inr_per_usd": None, "models": {}}


def table(path: Path | None = None) -> dict:
    """The price table, re-read when the file changes. A missing or broken file gives an empty table."""
    p = Path(path or settings.prices_path)
    try:
        mt = p.stat().st_mtime
    except OSError:
        return dict(_EMPTY)
    with _LOCK:
        if _CACHE["path"] == str(p) and _CACHE["mtime"] == mt and _CACHE["table"] is not None:
            return _CACHE["table"]
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
            t.setdefault("models", {})
            t.setdefault("currency", "USD")
        except (OSError, ValueError):
            t = dict(_EMPTY)
        _CACHE.update(path=str(p), mtime=mt, table=t)
        return t


def set_table(t: dict | None):
    """Tests: use this table (None = read the file again)."""
    with _LOCK:
        if t is None:
            _CACHE.update(path=None, mtime=None, table=None)
        else:
            _CACHE.update(path=str(settings.prices_path), mtime=_mtime(settings.prices_path), table=t)


def _mtime(p):
    try:
        return Path(p).stat().st_mtime
    except OSError:
        return None


def price(provider: str, model: str, t: dict | None = None) -> dict | None:
    models = (t or table()).get("models") or {}
    for key in (f"{provider}/{model}", f"{provider}/*", model):
        if key in models:
            return models[key]
    return None


@dataclass
class Cost:
    usd: float
    priced: bool
    input_per_million: float | None = None
    output_per_million: float | None = None


def cost(provider: str, model: str, tokens_in: int | None, tokens_out: int | None, t: dict | None = None) -> Cost:
    """USD for one call: tokens_in * input price + tokens_out * output price, per million tokens."""
    p = price(provider or "", model or "", t)
    if p is None:
        return Cost(0.0, False)
    pin, pout = float(p.get("input_per_million") or 0), float(p.get("output_per_million") or 0)
    usd = (int(tokens_in or 0) * pin + int(tokens_out or 0) * pout) / 1_000_000
    return Cost(round(usd, 10), True, pin, pout)


def inr_per_usd() -> float | None:
    v = table().get("inr_per_usd")
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def info() -> dict:
    t = table()
    return {"path": str(settings.prices_path), "currency": t.get("currency"), "inr_per_usd": t.get("inr_per_usd"),
            "models": sorted(k for k in (t.get("models") or {})),
            "examples": sorted(k for k, v in (t.get("models") or {}).items() if v.get("example"))}
