"""Проверка ключа Jev: «валиден ли ключ» — единый источник правды для слоя «глаза» и маски кадров.

Состояния:
  missing      — TYPESAFE_API_KEY не найден ни в окружении, ни в .env;
  invalid      — сервер ответил 401/403 (ключ отозван/неверный);
  valid        — сервер принял ключ (минимальный текстовый запрос, без картинок);
  unreachable  — сеть/прокси/5xx: ключ НЕ подтверждён, глаза выключены (fail-closed).

Результат кэшируется на диске (ключ не пишется — только его sha256[:12]): valid — 6 часов,
остальное — 5 минут. Секреты не печатаются и не попадают в `detail`.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .client import Jev, JevError
from .env import load_env

CACHE_PATH = Path.home() / ".cache" / "jev-core" / "key_status.json"
TTL_VALID = 6 * 3600
TTL_BAD = 300


@dataclass
class KeyStatus:
    state: str          # missing | invalid | valid | unreachable
    detail: str = ""
    cached: bool = False

    @property
    def valid(self) -> bool:
        return self.state == "valid"


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def _read_cache(path: Path) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _write_cache(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        os.chmod(path, 0o600)
    except OSError:
        pass  # кэш — оптимизация, не обязательность


def key_status(env_file: Path | str | None = None, use_cache: bool = True,
               cache_path: Path = CACHE_PATH, now: Callable[[], float] = time.time,
               jev_factory: Callable[[], Jev] | None = None) -> KeyStatus:
    load_env(env_file)
    key = os.environ.get("TYPESAFE_API_KEY", "").strip()
    if not key:
        return KeyStatus("missing", "TYPESAFE_API_KEY не задан (окружение, .env, ~/.config/jev/.env)")
    fp = _fingerprint(key)
    if use_cache:
        hit = _read_cache(cache_path).get(fp)
        if hit:
            ttl = TTL_VALID if hit["state"] == "valid" else TTL_BAD
            if now() - hit["t"] < ttl:
                return KeyStatus(hit["state"], hit.get("detail", ""), cached=True)
    try:
        jev = jev_factory() if jev_factory else Jev(timeout=10.0)
        jev.ask(None, {"ping": {"type": "noul", "instructions": "Is the statement in the state text true?"}},
                state_text="The sky is blue.", retries=1)
        status = KeyStatus("valid")
    except JevError as e:
        if e.status in (401, 403):
            status = KeyStatus("invalid", f"HTTP {e.status}: ключ отклонён сервером")
        else:
            status = KeyStatus("unreachable", f"сервер не подтвердил ключ ({'HTTP ' + str(e.status) if e.status else 'сеть/ретраи'})")
    except Exception as e:  # noqa: BLE001 — любая сбойная проверка = «не подтверждено»
        status = KeyStatus("unreachable", f"проверка не удалась: {type(e).__name__}")
    if use_cache:
        data = _read_cache(cache_path)
        data[fp] = {"state": status.state, "detail": status.detail, "t": now()}
        _write_cache(cache_path, data)
    return status
