# jev-core — общий клиент Jev (TypeSafe System One)

Один клиент для всех проектов: агент Мозаики (`Technocore/mosaic-jev-agent`, там остался тонкий
шим `jev.py`), слой «глаза» pixelbrowse (`tools/pixelbrowse/pixelbrowse_eyes.py`) и любые новые.

```python
from jev_core import Jev, prepare_image, key_status

st = key_status()                      # missing | invalid | valid | unreachable (кэш 6 ч / 5 мин)
if st.valid:
    jev = Jev()
    pim, _ = prepare_image(pil_image)  # лимиты Jev: стороны 280..1568 px
    r = jev.ask(pim, {"q": {"type": "noul", "instructions": "Is the Settings link visible in `screen`?"}})
    r.noul("q")                        # 0..1
```

## Установка

```bash
bash /home/sawa/GitHub/tools/jev-core/install.sh   # кладёт .pth в user-site: `import jev_core` из любого python3
```

Зависимости: `requests`, `pillow`. Тесты: `python3 -m pytest -q` (на подделках, сеть не нужна).

## Ключ и прокси

Порядок поиска (первое найденное выигрывает; уже заданные переменные окружения не перезаписываются):
окружение → `.env`, переданный проектом (`Jev(env_file=...)`) → `$JEV_ENV_FILE` →
**`~/.config/jev/.env`** (общий файл, права 600: `TYPESAFE_API_KEY`, при необходимости
`TYPESAFE_PROXY`). Прокси применяется только к `api.typesafe.ai` (`trust_env=False`).
Ключ и прокси нигде не печатаются; тексты сетевых ошибок не содержат URL прокси.

## Особенности API (из docs.typesafe.ai и практики)

- картинки PNG/JPEG, каждая сторона 280..1568 px, площадь ≤ 2 458 624 px;
- заголовок `TypeSafe-Danger-Zone-Images: true` обязателен для картинок и `box`;
- `box` ВСЕГДА возвращает рамку — всегда ставить парный `noul` «объект виден?»;
- `box` возвращает **нормализованные** координаты 0..1 относительно отправленной картинки;
- вопросы одного запроса идут пачкой (fan-out) — ~0.3–0.5 с на запрос.

## Проверка ключа (`key_status`)

Минимальный текстовый запрос без картинок: 200 → `valid`; 401/403 → `invalid`; сеть/5xx →
`unreachable` (ключ не подтверждён = не valid, fail-closed). В кэше (`~/.cache/jev-core/`) хранится
только `sha256(ключ)[:12]`.
