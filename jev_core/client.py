"""Клиент TypeSafe Jev (System One) для зрения агента.

Перенесён из mosaic-jev-agent/jev.py без изменения поведения (там остался тонкий шим).
Особенности, учтённые по документации docs.typesafe.ai:
  * картинки: PNG/JPEG, каждая сторона 280..1568 px, площадь <= 2 458 624 px;
  * заголовок `TypeSafe-Danger-Zone-Images: true` обязателен для картинок и Box;
  * Box ВСЕГДА возвращает рамку (даже если объекта нет) -> парный Noul "объект есть?";
  * Box возвращает НОРМАЛИЗОВАННЫЕ координаты 0..1 относительно картинки, которую отправили;
  * ключ и прокси берутся из окружения/.env; прокси применяется ТОЛЬКО к api.typesafe.ai.
"""
from __future__ import annotations

import io
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import requests
from PIL import Image

from .env import load_env

API_URL = "https://api.typesafe.ai/v1/systemone"
MAX_SIDE = 1568
MIN_SIDE = 280


def prepare_image(img: Image.Image) -> tuple[Image.Image, float]:
    """Привести картинку к лимитам Jev. Возвращает (картинка, масштаб относительно оригинала).

    Если сторона < 280 — увеличиваем (LANCZOS); если > 1568 — уменьшаем.
    """
    img = img.convert("RGB")
    w, h = img.size
    scale = 1.0
    if max(w, h) > MAX_SIDE:
        scale = MAX_SIDE / max(w, h)
    if min(w, h) * scale < MIN_SIDE:
        scale = MIN_SIDE / min(w, h)
    # после апскейла не должна превышаться сторона 1568
    if max(w, h) * scale > MAX_SIDE:
        # узкая полоска: дополняем полями до минимума вместо растяжения
        scale = MAX_SIDE / max(w, h)
        nw, nh = max(MIN_SIDE, round(w * scale)), max(MIN_SIDE, round(h * scale))
        small = img.resize((round(w * scale), round(h * scale)), Image.LANCZOS)
        canvas = Image.new("RGB", (nw, nh), (0, 0, 0))
        canvas.paste(small, (0, 0))
        return canvas, scale
    if scale != 1.0:
        img = img.resize((round(w * scale), round(h * scale)), Image.LANCZOS)
    return img, scale


def _jpeg(img: Image.Image, quality: int = 88) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


@dataclass
class Box:
    left: float
    top: float
    right: float
    bottom: float
    confidence: float | None = None

    @property
    def center(self) -> tuple[float, float]:
        return (self.left + self.right) / 2, (self.top + self.bottom) / 2

    @property
    def area(self) -> float:
        return max(0.0, self.right - self.left) * max(0.0, self.bottom - self.top)


@dataclass
class Result:
    answers: dict
    latency: float
    usage: dict = field(default_factory=dict)
    model: str = ""

    def noul(self, name: str) -> float:
        return float(self.answers[name]["noul"])

    def choice(self, name: str) -> tuple[str, float, dict]:
        a = self.answers[name]
        return a["choice"], float(a.get("confidence") or 0.0), a.get("probabilities", {})

    def box(self, name: str) -> Box:
        a = self.answers[name]
        b = a["box"]
        return Box(b["left"], b["top"], b["right"], b["bottom"], a.get("confidence"))


class JevError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Jev:
    def __init__(self, model: str = "jev-latest", use_proxy: bool = True, timeout: float = 30.0,
                 log_path: Path | None = None, env_file: Path | str | None = None):
        load_env(env_file)
        self.key = os.environ["TYPESAFE_API_KEY"]
        proxy = os.environ.get("TYPESAFE_PROXY") if use_proxy else None
        self.proxies = {"https": proxy, "http": proxy} if proxy else None
        self.model = model
        self.timeout = timeout
        self.session = requests.Session()
        self.session.trust_env = False  # не подхватывать глобальные прокси: только наш, только для TypeSafe
        self.log_path = log_path
        self.calls = 0
        self.total_latency = 0.0
        self.total_tokens = 0

    def ask(self, image: Image.Image | dict | None, questions: dict, state_text: str | None = None,
            retries: int = 3) -> Result:
        """Один запрос, несколько вопросов разом (fan-out).

        image: одна картинка (имя в state = `screen`) ИЛИ dict {имя: картинка} для нескольких
        (например кропы углов `tl`,`tr`,`bl`,`br`). В instructions ссылаться на картинку по имени.
        Все картинки должны быть уже приведены prepare_image().
        """
        body: dict = {"model": self.model, "questions": questions}
        files = None
        if image is not None:
            imgs = image if isinstance(image, dict) else {"screen": image}
            state: dict = {}
            assets: dict = {}
            files = {}
            for i, (name, im) in enumerate(imgs.items()):
                ref = str(uuid.uuid4())
                state[name] = ref
                part = f"img_{i}"
                assets[ref] = {"type": "image", "part": part}
                files[part] = (f"{name}.jpg", _jpeg(im), "image/jpeg")
            if state_text:
                state["note"] = state_text
            body["state"] = state
            body["assets"] = assets
            files = {"request": (None, json.dumps(body), "application/json"), **files}
        else:
            body["state"] = state_text or ""
        headers = {"Authorization": f"Bearer {self.key}", "TypeSafe-Danger-Zone-Images": "true"}

        last = None
        for attempt in range(retries):
            t0 = time.time()
            try:
                if files is not None:
                    # файловые части нельзя переиспользовать как поток — собираем заново
                    fl = {k: (v[0], io.BytesIO(v[1]) if isinstance(v[1], (bytes, bytearray)) else v[1], v[2])
                          for k, v in files.items()}
                    r = self.session.post(API_URL, headers=headers, files=fl,
                                          proxies=self.proxies, timeout=self.timeout)
                else:
                    r = self.session.post(API_URL, headers=headers, json=body,
                                          proxies=self.proxies, timeout=self.timeout)
            except requests.RequestException as e:
                last = f"network: {type(e).__name__}"
                time.sleep(0.6 * (attempt + 1))
                continue
            dt = time.time() - t0
            if r.status_code in (429, 529) or r.status_code >= 500:
                last = f"HTTP {r.status_code}: {r.text[:200]}"
                time.sleep(float(r.headers.get("retry-after", 0.8 * (attempt + 1))))
                continue
            if r.status_code != 200:
                raise JevError(f"HTTP {r.status_code}: {r.text[:500]}", status=r.status_code)
            data = r.json()
            self.calls += 1
            self.total_latency += dt
            usage = data.get("usage", {})
            self.total_tokens += usage.get("input_tokens", 0)
            res = Result(data["answers"], dt, usage, data.get("model", ""))
            if self.log_path:
                with open(self.log_path, "a") as f:
                    f.write(json.dumps({"t": time.time(), "dt": round(dt, 3), "usage": usage,
                                        "answers": data["answers"]}, ensure_ascii=False) + "\n")
            return res
        raise JevError(f"исчерпаны ретраи: {last}")
