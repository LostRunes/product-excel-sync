"""Tests for product_sync.ai_assist (advisory LLM second opinion). No network: every call is faked."""
from __future__ import annotations

import copy
import io
import json
import logging
import shutil
import urllib.error

import openpyxl
import pytest

from conftest import REAL_FARMER, REAL_PRODUCTS, farmer, make_catalogue, product_row
from product_sync import ai_assist, cli
from product_sync.ai_assist import AiAdvisor, AiError, AiSuggestion, load_api_key
from product_sync.config import PROJECT_ROOT
from product_sync.matcher import Matcher
from product_sync.models import Status
from product_sync.pipeline import run

ENV = "GROQ_API_KEY"
FAKE_KEY = "test-key-not-real-123"
AI_COLUMN = "AI suggestion (advisory)"


@pytest.fixture(autouse=True)
def no_network_no_real_key(monkeypatch):
    """No test may see a real key or open a connection."""
    monkeypatch.delenv(ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted in a test")
    monkeypatch.setattr(ai_assist.urllib.request, "urlopen", refuse)


# --------------------------------------------------------------------------------------
# load_api_key
# --------------------------------------------------------------------------------------

def test_key_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV, f"  {FAKE_KEY} ")
    (tmp_path / ".env").write_text(f"{ENV}=from-file\n", encoding="utf-8")
    assert load_api_key(ENV, tmp_path) == FAKE_KEY            # environment wins over .env


@pytest.mark.parametrize("line", [f"{ENV}={FAKE_KEY}", f'{ENV} = "{FAKE_KEY}"', f"{ENV}='{FAKE_KEY}'"])
def test_key_from_dotenv(tmp_path, line):
    (tmp_path / ".env").write_text(f"# comment\nOTHER=x\n{line}\n", encoding="utf-8")
    assert load_api_key(ENV, tmp_path) == FAKE_KEY


def test_key_absent(tmp_path):
    assert load_api_key(ENV, tmp_path) is None
    (tmp_path / ".env").write_text("OTHER=x\n", encoding="utf-8")
    assert load_api_key(ENV, tmp_path) is None
    (tmp_path / ".env").write_text(f"{ENV}=\n", encoding="utf-8")
    assert load_api_key(ENV, tmp_path) is None


def test_advisor_without_key_raises(tmp_path):
    with pytest.raises(AiError, match=ENV):
        AiAdvisor({}, tmp_path, matcher=None)


def test_advisor_custom_env_name(monkeypatch, tmp_path):
    monkeypatch.setenv("MY_AI_KEY", FAKE_KEY)
    adv = AiAdvisor({"api_key_env": "MY_AI_KEY", "base_url": "https://example.invalid/v1/"}, tmp_path, None)
    assert adv.key == FAKE_KEY
    assert adv.url == "https://example.invalid/v1/chat/completions"


# --------------------------------------------------------------------------------------
# suggest()
# --------------------------------------------------------------------------------------

@pytest.fixture
def review_setup(tmp_path, settings, monkeypatch):
    """A REVIEW result for 'Tomato 250 gm' whose first candidate 'Tomato' has variants 500 gm, 1 kg."""
    rows = [product_row("Tomato", 500, "gm"), product_row("Tomato", 1, "kg"), product_row("Tomato Cherry", 250, "gm")]
    m = Matcher(make_catalogue(tmp_path, settings, rows), settings)
    result = m.match(farmer("Tomato", 250, "gm"))
    assert result.status is Status.REVIEW and result.best.product_name == "Tomato"
    monkeypatch.setenv(ENV, FAKE_KEY)
    return AiAdvisor({}, tmp_path, m), result, m


def fake_answer(monkeypatch, answer):
    calls = []

    def _call(self, prompt):
        calls.append(prompt)
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(AiAdvisor, "_call", _call)
    return calls


def test_suggest_maps_numbers_to_names(review_setup, monkeypatch):
    adv, result, _ = review_setup
    calls = fake_answer(monkeypatch, {"match": 1, "variant": 2, "confidence": 0.9, "reason": "same item"})
    s = adv.suggest(result)
    assert s == AiSuggestion("Tomato", "1 kg", 0.9, "same item")
    assert "Tomato" in s.text() and "1 kg" in s.text() and "90%" in s.text()
    prompt = calls[0]
    assert "'Tomato'" in prompt and "250 gm" in prompt and "v1: 500 gm" in prompt and "v2: 1 kg" in prompt


def test_suggest_variant_null_or_out_of_range(review_setup, monkeypatch):
    adv, result, _ = review_setup
    for v in (None, 0, 9, "x", True):
        fake_answer(monkeypatch, {"match": 1, "variant": v, "confidence": 0.5, "reason": "r"})
        s = adv.suggest(result)
        assert s.product == "Tomato" and s.variant is None
        assert "no fitting variant" in s.text()


@pytest.mark.parametrize("match, variant", [("1", "2"), (1.0, 2.0), (" 1 ", 2)])
def test_suggest_integer_like_values_accepted(review_setup, monkeypatch, match, variant):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": match, "variant": variant, "confidence": 0.9, "reason": "r"})
    s = adv.suggest(result)
    assert s.product == "Tomato" and s.variant == "1 kg"


@pytest.mark.parametrize("conf", [float("nan"), float("inf"), True])
def test_suggest_non_finite_or_bool_confidence_is_zero(review_setup, monkeypatch, conf):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": None, "variant": None, "confidence": conf, "reason": "r"})
    assert adv.suggest(result).confidence == 0.0


def test_suggest_match_null(review_setup, monkeypatch):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": None, "variant": None, "confidence": 0.8, "reason": "different item"})
    s = adv.suggest(result)
    assert s.product is None and s.variant is None
    assert s.text().startswith("No match (80%)")


@pytest.mark.parametrize("match", [0, 99, -1, "x", 1.5, True, False, [1], {"x": 1}])
def test_suggest_bad_match_value(review_setup, monkeypatch, match):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": match, "variant": 1, "confidence": 0.7, "reason": "r"})
    s = adv.suggest(result)
    assert s.product is None and s.variant is None


@pytest.mark.parametrize("conf, expected", [("high", 0.0), (None, 0.0), (5, 1.0), (-2, 0.0), ("0.4", 0.4),
                                            ([1], 0.0)])
def test_suggest_bad_confidence(review_setup, monkeypatch, conf, expected):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": 1, "variant": 1, "confidence": conf, "reason": "r"})
    assert adv.suggest(result).confidence == expected


def test_suggest_reason_trimmed_and_missing(review_setup, monkeypatch):
    adv, result, _ = review_setup
    fake_answer(monkeypatch, {"match": 1, "reason": "x" * 1000})
    assert len(adv.suggest(result).reason) == 300
    fake_answer(monkeypatch, {"match": 1})
    assert adv.suggest(result).reason == ""


def test_suggest_no_candidates_no_call(review_setup, monkeypatch):
    adv, result, _ = review_setup
    calls = fake_answer(monkeypatch, {"match": 1})
    result.candidates = []
    assert adv.suggest(result) is None
    assert calls == []


# --------------------------------------------------------------------------------------
# _call(): HTTP layer, faked urlopen
# --------------------------------------------------------------------------------------

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def patch_urlopen(monkeypatch, behaviour):
    seen = []

    def urlopen(req, timeout=None):
        seen.append((req, timeout))
        if isinstance(behaviour, Exception):
            raise behaviour
        return FakeResponse(behaviour if isinstance(behaviour, bytes) else json.dumps(behaviour).encode())
    monkeypatch.setattr(ai_assist.urllib.request, "urlopen", urlopen)
    return seen


def chat(content):
    return {"choices": [{"message": {"content": content}}]}


@pytest.fixture
def advisor(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV, FAKE_KEY)
    return AiAdvisor({"timeout_seconds": 7, "model": "test-model"}, tmp_path, None)


def test_call_success_and_request(advisor, monkeypatch):
    seen = patch_urlopen(monkeypatch, chat('Sure: {"match": 2, "variant": null, "confidence": 0.5}'))
    assert advisor._call("hello") == {"match": 2, "variant": None, "confidence": 0.5}
    req, timeout = seen[0]
    assert timeout == 7
    assert req.get_method() == "POST"
    assert req.full_url.endswith("/chat/completions")
    assert req.get_header("Authorization") == f"Bearer {FAKE_KEY}"
    body = json.loads(req.data)
    assert body["model"] == "test-model" and body["temperature"] == 0
    assert body["messages"][1]["content"] == "hello"


def test_call_http_error(advisor, monkeypatch):
    err = urllib.error.HTTPError("https://x", 401, "Unauthorized", {}, io.BytesIO(b'{"error":"invalid key"}'))
    patch_urlopen(monkeypatch, err)
    with pytest.raises(AiError, match="HTTP 401") as exc:
        advisor._call("p")
    assert "invalid key" in str(exc.value)
    assert FAKE_KEY not in str(exc.value)


@pytest.mark.parametrize("err", [urllib.error.URLError("no route"), TimeoutError("timed out"),
                                 ConnectionResetError("reset")])
def test_call_not_reachable(advisor, monkeypatch, err):
    patch_urlopen(monkeypatch, err)
    with pytest.raises(AiError, match="not reachable"):
        advisor._call("p")


@pytest.mark.parametrize("payload, message", [
    (chat("I think it is the first one"), "not JSON"),
    (chat("{not: valid json}"), "not valid JSON"),
    (chat(None), "not JSON"),
    ({"unexpected": True}, "unexpected response"),
    ({"choices": []}, "unexpected response"),
])
def test_call_bad_content(advisor, monkeypatch, payload, message):
    patch_urlopen(monkeypatch, payload)
    with pytest.raises(AiError, match=message):
        advisor._call("p")


BODY_NOT_JSON = ("ai_assist.py:112 json.load(resp) raises JSONDecodeError (a ValueError) for a non-JSON HTTP "
                 "body; it is not converted to AiError, so advise() does not catch it")


def test_call_response_body_not_json(advisor, monkeypatch):
    patch_urlopen(monkeypatch, b"<html>502 Bad Gateway</html>")
    with pytest.raises(AiError):
        advisor._call("p")


def test_pipeline_survives_non_json_ai_body(settings, tmp_path, monkeypatch):
    s = copy.deepcopy(settings)
    s.base_dir = tmp_path
    s.raw.setdefault("ai", {})["enabled"] = True
    monkeypatch.setenv(ENV, FAKE_KEY)
    patch_urlopen(monkeypatch, b"<html>502 Bad Gateway</html>")
    result = run(s, REAL_PRODUCTS, REAL_FARMER, tmp_path / "out")
    assert len(result.plan.changes) == 7


# --------------------------------------------------------------------------------------
# advise()
# --------------------------------------------------------------------------------------

@pytest.fixture
def many_results(tmp_path, settings, monkeypatch):
    rows = [product_row("Tomato", 500, "gm"), product_row("Onion", 1, "kg"), product_row("Potato", 1, "kg"),
            product_row("Carrot", 1, "kg"), product_row("Okra", 1, "kg")]
    m = Matcher(make_catalogue(tmp_path, settings, rows), settings)
    recs = [farmer("Onion", 1, "kg", index=0),          # MATCHED
            farmer("Tomato", 250, "gm", index=1),       # REVIEW (no 250 gm)
            farmer("Potato", 5, "kg", index=2),         # REVIEW
            farmer("Carrot Ooty", 1, "kg", index=3),    # REVIEW (score 88)
            farmer("Okra", 3, "kg", index=4),           # REVIEW
            farmer("Dragon Fruit", 1, "kg", category="Fruits", index=5)]   # UNMATCHED, no candidates
    results = m.match_all(recs)
    assert [r.status for r in results] == [Status.MATCHED] + [Status.REVIEW] * 4 + [Status.UNMATCHED]
    assert results[5].candidates == []
    monkeypatch.setenv(ENV, FAKE_KEY)
    return m, results, tmp_path


def test_advise_only_review_and_unmatched_with_candidates(many_results, monkeypatch):
    m, results, tmp = many_results
    calls = fake_answer(monkeypatch, {"match": 1, "variant": 1, "confidence": 0.6, "reason": "r"})
    statuses = [r.status for r in results]
    indices = [r.product_index for r in results]
    assert AiAdvisor({}, tmp, m).advise(results) == 4
    assert len(calls) == 4
    assert results[0].ai is None and results[5].ai is None
    assert all(r.ai is not None for r in results[1:5])
    assert [r.status for r in results] == statuses        # advisory only
    assert [r.product_index for r in results] == indices


def test_advise_unmatched_with_candidates_is_advised(tmp_path, settings, monkeypatch):
    m = Matcher(make_catalogue(tmp_path, settings, [product_row("Mango Leaves"), product_row("Onion")]), settings)
    r = m.match(farmer("Mint Leaves", 1, "Bundle", category="Leafy Vegetables"))
    assert r.status is Status.UNMATCHED and r.candidates
    monkeypatch.setenv(ENV, FAKE_KEY)
    fake_answer(monkeypatch, {"match": None, "confidence": 0.9, "reason": "different"})
    assert AiAdvisor({}, tmp_path, m).advise([r]) == 1
    assert r.ai.product is None and r.status is Status.UNMATCHED


def test_advise_respects_max_rows(many_results, monkeypatch):
    m, results, tmp = many_results
    calls = fake_answer(monkeypatch, {"match": 1})
    assert AiAdvisor({"max_rows": 2}, tmp, m).advise(results) == 2
    assert len(calls) == 2
    assert [r.ai is not None for r in results] == [False, True, True, False, False, False]


def sequence(monkeypatch, outcomes):
    it = iter(outcomes)
    calls = []

    def _call(self, prompt):
        calls.append(prompt)
        out = next(it)
        if isinstance(out, Exception):
            raise out
        return out
    monkeypatch.setattr(AiAdvisor, "_call", _call)
    return calls


def test_advise_continues_after_one_failure(many_results, monkeypatch):
    m, results, tmp = many_results
    ok = {"match": 1, "confidence": 0.5}
    calls = sequence(monkeypatch, [ok, AiError("AI answer was not JSON"), ok, ok])
    assert AiAdvisor({}, tmp, m).advise(results) == 3
    assert len(calls) == 4
    assert results[2].ai is None


@pytest.mark.parametrize("fatal", ["AI API returned HTTP 401: invalid key", "AI API not reachable: no route"])
def test_advise_stops_after_fatal_error(many_results, monkeypatch, fatal):
    m, results, tmp = many_results
    ok = {"match": 1, "confidence": 0.5}
    calls = sequence(monkeypatch, [ok, AiError(fatal), ok, ok])
    assert AiAdvisor({}, tmp, m).advise(results) == 1
    assert len(calls) == 2
    assert all(r.ai is None for r in results[2:])


def test_advise_key_never_logged(many_results, monkeypatch, caplog):
    m, results, tmp = many_results
    sequence(monkeypatch, [AiError("AI API returned HTTP 401: invalid key")])
    with caplog.at_level(logging.DEBUG, logger="product_sync"):
        AiAdvisor({}, tmp, m).advise(results)
    assert FAKE_KEY not in caplog.text


# --------------------------------------------------------------------------------------
# pipeline.run and CLI with AI enabled (fake advisor, project dir = tmp_path)
# --------------------------------------------------------------------------------------

EXPECTED_CHANGES = {
    (89, "stock"): (990, 1035),
    (517, "price"): (69, 55), (517, "mrp_price"): (70, 55), (517, "stock"): (0, 8),
    (522, "stock"): (3, 8),
    (527, "price"): (25, 21), (527, "stock"): (1, 5),
}
EXPECTED_COUNTS = {"MATCHED": 4, "REVIEW": 1, "UNMATCHED": 4, "SKIPPED": 0}


@pytest.fixture
def ai_settings(settings, tmp_path):
    s = copy.deepcopy(settings)
    s.base_dir = tmp_path                       # .env is looked up here, not in the real project
    s.raw.setdefault("ai", {})["enabled"] = True
    return s


def sheet_rows(path, sheet):
    ws = openpyxl.load_workbook(path)[sheet]
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    h = next(i for i, r in enumerate(rows) if AI_COLUMN in r or "Issue" in r)
    return rows[h], rows[h + 1:]


def test_pipeline_ai_suggestion_in_report(ai_settings, tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(f"{ENV}={FAKE_KEY}\n", encoding="utf-8")
    calls = fake_answer(monkeypatch, {"match": 1, "variant": 1, "confidence": 0.75, "reason": "fake advice"})
    result = run(ai_settings, REAL_PRODUCTS, REAL_FARMER, tmp_path / "out")
    assert result.counts == EXPECTED_COUNTS
    assert {(c.sheet_row, c.column): (c.old, c.new) for c in result.plan.changes} == EXPECTED_CHANGES
    assert calls, "advisor was not used"
    assert all(r.ai is None for r in result.results if r.status is Status.MATCHED)

    rose = next(r for r in result.results if r.farmer.name == "Rose Apple")
    assert rose.status is Status.REVIEW and rose.product_index is None
    header, rows = sheet_rows(result.report_path, "Needs Review")
    col = header.index(AI_COLUMN)
    row = next(r for r in rows if r[header.index("Farmer product")] == "Rose Apple")
    assert rose.best.product_name in row[col] and "fake advice" in row[col] and "75%" in row[col]

    header, rows = sheet_rows(result.report_path, "Unmatched (New Products)")
    assert AI_COLUMN in header
    for path in (result.report_path, tmp_path / "out" / ".ledger.json"):
        assert FAKE_KEY not in path.read_bytes().decode("latin-1")


def test_pipeline_ai_enabled_without_key(ai_settings, tmp_path, monkeypatch):
    calls = fake_answer(monkeypatch, {"match": 1})
    result = run(ai_settings, REAL_PRODUCTS, REAL_FARMER, tmp_path / "out")
    assert calls == []
    assert result.counts == EXPECTED_COUNTS
    assert len(result.plan.changes) == 7
    assert result.updated_path.is_file()
    skipped = [i for i in result.issues if i.severity == "warning" and "AI suggestions skipped" in i.message]
    assert len(skipped) == 1 and ENV in skipped[0].message
    header, rows = sheet_rows(result.report_path, "Data Issues")
    assert any(any("AI suggestions skipped" in str(v) for v in r) for r in rows)


def test_pipeline_ai_disabled_never_constructs_advisor(settings, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("AiAdvisor used while ai.enabled is false")
    monkeypatch.setattr("product_sync.pipeline.AiAdvisor", boom)
    s = copy.deepcopy(settings)
    s.raw.setdefault("ai", {})["enabled"] = False
    result = run(s, REAL_PRODUCTS, REAL_FARMER, tmp_path / "out")
    assert not any("AI" in i.message for i in result.issues)


@pytest.fixture
def tmp_config(tmp_path):
    """A copy of config/ under tmp_path, so load_settings' project dir (and its .env) is tmp_path."""
    cfg = tmp_path / "config"
    cfg.mkdir()
    for name in ("settings.yaml", "synonyms.yaml"):
        shutil.copy(PROJECT_ROOT / "config" / name, cfg / name)
    yield cfg / "settings.yaml"
    root = logging.getLogger("product_sync")
    for h in list(root.handlers):
        h.close()
        root.removeHandler(h)


def test_cli_ai_flag_without_key(tmp_path, tmp_config, monkeypatch):
    calls = fake_answer(monkeypatch, {"match": 1})
    out = tmp_path / "out"
    code = cli.main(["--config", str(tmp_config), "--products", str(REAL_PRODUCTS), "--farmer", str(REAL_FARMER),
                     "--out", str(out), "-q", "--ai"])
    assert code == cli.EXIT_OK
    assert calls == []
    assert "AI suggestions skipped" in (out / "run.log").read_text(encoding="utf-8")


def test_cli_ai_flag_with_key(tmp_path, tmp_config, monkeypatch):
    (tmp_path / ".env").write_text(f"{ENV}={FAKE_KEY}\n", encoding="utf-8")
    calls = fake_answer(monkeypatch, {"match": None, "confidence": 0.9, "reason": "different"})
    out = tmp_path / "out"
    code = cli.main(["--config", str(tmp_config), "--products", str(REAL_PRODUCTS), "--farmer", str(REAL_FARMER),
                     "--out", str(out), "-q", "--ai"])
    assert code == cli.EXIT_OK
    assert calls
    assert FAKE_KEY not in (out / "run.log").read_text(encoding="utf-8")
