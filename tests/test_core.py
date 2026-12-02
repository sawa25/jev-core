"""Тесты jev-core на подделках: сеть и ключ не нужны."""
import io
import json

import pytest
from PIL import Image

from jev_core import MAX_SIDE, MIN_SIDE, Jev, JevError, key_status, load_env, prepare_image
from jev_core import client as client_mod


class FakeResp:
    def __init__(self, status=200, payload=None, text="", headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.trust_env = True

    def post(self, url, **kw):
        self.calls.append((url, kw))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


OK = {"answers": {"q": {"type": "noul", "noul": 0.9}}, "usage": {"input_tokens": 10}, "model": "jev-latest"}


@pytest.fixture(autouse=True)
def _no_real_env(monkeypatch, tmp_path):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_PROXY", raising=False)
    monkeypatch.delenv("JEV_ENV_FILE", raising=False)
    monkeypatch.setattr("jev_core.env.SHARED_ENV", tmp_path / "no-shared.env")
    monkeypatch.setattr(client_mod.time, "sleep", lambda s: None)


def _jev(monkeypatch, responses):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k-test")
    j = Jev()
    j.session = FakeSession(responses)
    return j


@pytest.mark.parametrize("size", [(100, 100), (2000, 1000), (3000, 40), (300, 300), (1568, 1568)])
def test_prepare_image_limits(size):
    img, _ = prepare_image(Image.new("RGB", size, "gray"))
    assert MIN_SIDE <= min(img.size) and max(img.size) <= MAX_SIDE
    assert img.size[0] * img.size[1] <= 2_458_624


def test_load_env_priority_and_no_override(monkeypatch, tmp_path):
    proj = tmp_path / "proj.env"
    shared = tmp_path / "shared.env"
    proj.write_text("TYPESAFE_API_KEY=from-proj\n# c\nOTHER=1\n")
    shared.write_text("TYPESAFE_API_KEY=from-shared\nTYPESAFE_PROXY=http://p\n")
    monkeypatch.setattr("jev_core.env.SHARED_ENV", shared)
    load_env(proj)
    import os
    assert os.environ["TYPESAFE_API_KEY"] == "from-proj"       # проектный .env раньше общего
    assert os.environ["TYPESAFE_PROXY"] == "http://p"          # недостающее берётся из общего
    monkeypatch.delenv("OTHER", raising=False)


def test_environment_variable_beats_files(monkeypatch, tmp_path):
    monkeypatch.setenv("TYPESAFE_API_KEY", "from-env")
    f = tmp_path / "a.env"
    f.write_text("TYPESAFE_API_KEY=from-file\n")
    load_env(f)
    import os
    assert os.environ["TYPESAFE_API_KEY"] == "from-env"


def test_ask_sends_images_with_danger_header_and_proxy_only_for_typesafe(monkeypatch):
    monkeypatch.setenv("TYPESAFE_PROXY", "http://proxy:1")
    monkeypatch.setenv("TYPESAFE_API_KEY", "k-test")
    j = Jev()
    assert j.session.trust_env is False                        # глобальные прокси окружения не подхватываются
    j.session = FakeSession([FakeResp(200, OK)])
    res = j.ask(Image.new("RGB", (400, 400)), {"q": {"type": "noul", "instructions": "x?"}})
    url, kw = j.session.calls[0]
    assert url == client_mod.API_URL
    assert kw["headers"]["TypeSafe-Danger-Zone-Images"] == "true"
    assert kw["proxies"] == {"https": "http://proxy:1", "http": "http://proxy:1"}
    body = json.loads(kw["files"]["request"][1])
    assert list(body["state"].keys())[0] == "screen" and "assets" in body
    assert res.noul("q") == 0.9 and j.calls == 1


def test_retries_on_5xx_then_ok(monkeypatch):
    j = _jev(monkeypatch, [FakeResp(503, text="busy"), FakeResp(200, OK)])
    assert j.ask(None, {"q": {"type": "noul", "instructions": "x?"}}).noul("q") == 0.9
    assert len(j.session.calls) == 2


def test_401_is_not_retried(monkeypatch):
    j = _jev(monkeypatch, [FakeResp(401, text="no")])
    with pytest.raises(JevError) as e:
        j.ask(None, {"q": {"type": "noul", "instructions": "x?"}})
    assert e.value.status == 401 and len(j.session.calls) == 1


def test_network_error_does_not_leak_proxy_url(monkeypatch):
    import requests
    j = _jev(monkeypatch, [requests.ConnectionError("proxy http://user:pass@h:1 down")] * 3)
    with pytest.raises(JevError) as e:
        j.ask(None, {"q": {"type": "noul", "instructions": "x?"}})
    assert "pass" not in str(e.value) and "user" not in str(e.value)


def test_key_status_missing(tmp_path):
    st = key_status(cache_path=tmp_path / "c.json")
    assert st.state == "missing" and not st.valid


def _factory(responses):
    def make():
        j = Jev()
        j.session = FakeSession(responses)
        return j
    return make


def test_key_status_valid_invalid_unreachable_and_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("TYPESAFE_API_KEY", "k-test")
    cache = tmp_path / "c.json"
    t = [1000.0]
    now = lambda: t[0]  # noqa: E731

    ok = key_status(cache_path=cache, now=now, jev_factory=_factory([FakeResp(200, OK)]))
    assert ok.state == "valid" and not ok.cached
    # второй вызов — из кэша, сеть не нужна (фабрика с пустым списком упала бы на pop)
    again = key_status(cache_path=cache, now=now, jev_factory=_factory([]))
    assert again.valid and again.cached
    assert "k-test" not in cache.read_text()                   # ключ в кэш не пишется

    t[0] += 7 * 3600                                           # TTL valid истёк -> перепроверка
    bad = key_status(cache_path=cache, now=now, jev_factory=_factory([FakeResp(401, text="x")]))
    assert bad.state == "invalid" and not bad.valid

    t[0] += 301                                                # TTL bad истёк -> перепроверка
    down = key_status(cache_path=cache, now=now, jev_factory=_factory([FakeResp(503, text="x")]))
    assert down.state == "unreachable" and not down.valid      # fail-closed: не подтверждён = не valid
