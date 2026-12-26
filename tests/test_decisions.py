"""按 Google Decisions API 返回结构离线回放，不使用真实密钥。"""
import io
import json
import urllib.request

import pytest

from cardmaker.config import LLMSettings
from cardmaker.llm.client import Usage, make_llm
from cardmaker.pipeline.meaning_check import check_meanings
from cardmaker.templates.loader import load_template
from test_meaning_check import FakeDictionary, card


def test_decision_ranks_only_dictionary_senses_without_sending_sentences(monkeypatch):
    settings = LLMSettings()
    settings.apply_preset("gemini")
    settings.api_key = "test-placeholder"
    settings.use_decision = True
    template = load_template("vocab_reading")
    cards = [card(template, "배", "", "배를 깎아 먹었다.") for _ in range(4)]
    requests = []

    def respond(request, timeout):
        requests.append(request)
        def choice(label, p):
            return {"type": "choice", "choice": label, "confidence": p, "probabilities": {label: p}}
        data = {"answers": {"q0": choice("s3", .97), "q1": choice("s1", .55),
                            "q2": choice("other", .99), "q3": choice("s99", .99)},
                "usage": {"total_input_tokens": 430, "total_output_tokens": 0}}
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(urllib.request, "urlopen", respond)
    usage = Usage()
    check_meanings(cards, template, FakeDictionary(), make_llm(settings), usage=usage)
    assert len(requests) == 1
    req = requests[0]
    assert req.full_url == "https://generativelanguage.googleapis.com/v1beta/decisions"
    assert req.get_header("X-goog-api-key") == settings.api_key
    body = json.loads(req.data)
    assert body["model"] == "gemini-decision-2" and "배를 깎아 먹었다." not in json.dumps(body, ensure_ascii=False)
    assert "other" in body["questions"]["q0"]["criteria"]
    assert cards[0].data["meaning"] == "梨" and cards[0].selected
    assert cards[0].context["dict_check"]["confidence"] == .97
    assert all(not c.selected and c.data["meaning"] == "" for c in cards[1:])
    assert usage.calls == 1 and usage.total_tokens == usage.decision_tokens == 430


def test_decision_cost_is_separate_after_reopening():
    from pathlib import Path
    from cardmaker.pipeline.runner import load_result
    from cardmaker.storage import TaskStore

    store = TaskStore()
    task = store.create_task(Path("demo.pdf"), "test", "vocab_reading", {}, {"price_input_per_m": 1}, 1, [])
    store.add_check_usage(task, Usage(prompt_tokens=700, calls=2, decision_tokens=600))
    result, _ = load_result(store, task)
    assert result.cost == pytest.approx(.0001)
    assert result.usage.total_tokens == 700
    assert "Gemini Decision 2" in result.summary_text() and "600" in result.summary_text()


def test_decision_failure_keeps_original_and_explains_review(monkeypatch):
    settings = LLMSettings()
    settings.apply_preset("gemini")
    settings.api_key = "test-placeholder"
    settings.use_decision = True
    template = load_template("vocab_reading")
    ambiguous = card(template, "배", "", "배를 깎아 먹었다.")
    def timeout(*args, **kwargs):
        raise TimeoutError()
    monkeypatch.setattr(urllib.request, "urlopen", timeout)
    check_meanings([ambiguous], template, FakeDictionary(), make_llm(settings))
    assert not ambiguous.selected and ambiguous.data["meaning"] == ""
    assert "Gemini Decision 2" in ambiguous.context["dict_check"]["note"]


def test_decision_ignores_a_custom_gemini_url():
    settings = LLMSettings(provider="gemini", base_url="https://proxy.invalid/v1",
                           api_key="test-placeholder", use_decision=True)
    assert getattr(make_llm(settings), "decisions", None) is None
