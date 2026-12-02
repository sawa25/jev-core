"""Где лежит ключ Jev и как его найти. Секреты не печатаются и не логируются нигде в этом пакете.

Порядок (первое найденное выигрывает; уже заданные переменные окружения не перезаписываются):
  1. переменные окружения процесса (TYPESAFE_API_KEY, TYPESAFE_PROXY);
  2. файл из аргумента `path` (проекты передают свой .env, напр. mosaic-jev-agent/.env);
  3. файл из $JEV_ENV_FILE;
  4. ~/.config/jev/.env  (общий файл пользователя, права 600).
"""
from __future__ import annotations

import os
from pathlib import Path

SHARED_ENV = Path.home() / ".config" / "jev" / ".env"


def _read_env_file(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def load_env(path: Path | str | None = None) -> None:
    """Подтянуть переменные из .env-файлов (см. порядок в докстринге модуля)."""
    if path:
        _read_env_file(Path(path))
    shared = os.environ.get("JEV_ENV_FILE")
    if shared:
        _read_env_file(Path(shared))
    _read_env_file(SHARED_ENV)
