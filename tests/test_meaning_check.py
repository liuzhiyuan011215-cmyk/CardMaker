"""用词典核对单词卡释义（假词典 + 假模型，不联网、不花 token）。"""
import json
import threading

from dataclasses import replace

import pytest

from cardmaker.dictionary import ECDICT_NAME, KOWIKT_NAME, WIKTIONARY_NAME, DictError, Entry, Sense, supports
from cardmaker.pipeline import meaning_check
from cardmaker.pipeline.meaning_check import (check_meanings, matches, pick_senses, real_typos,
                                              settle_examples)
from cardmaker.pipeline.result import Card
from cardmaker.pipeline.runner import GenerateOptions, load_result, run_generation
from cardmaker.storage import TaskStore
from cardmaker.templates.loader import load_template
from conftest import FakeLLM

BAE = [Entry("1", "배", 1, "명사", [Sense(1, "사람이나 동물의 몸에서 내장이 들어 있는 곳.", "肚子", "人或动物的腹部。")]),
       Entry("2", "배", 2, "명사", [Sense(1, "사람이나 짐을 싣고 물 위를 다니는 교통수단.", "船", "水上交通工具。")]),
       Entry("3", "배", 3, "명사", [Sense(1, "배나무의 열매.", "梨", "梨树的果实。")])]
WORDS = {
    "배": BAE,
    "학교": [Entry("4", "학교", 0, "명사", [Sense(1, "학생을 가르치는 기관.", "学校", "教育学生的机构。")])],
    "사과": [Entry("5", "사과", 1, "명사", [Sense(1, "사과나무의 열매.", "苹果", "苹果树的果实。")]),
             Entry("6", "사과", 2, "명사", [Sense(1, "잘못을 인정하고 용서를 빎.", "道歉", "承认错误并请求原谅。")])],
}


class FakeDictionary:
    """默认像韩国语基础词典：只查韩语单词、只有中英日译词；everything=True 时像维基词典，什么词都查。"""

    def __init__(self, words=WORDS, fail=False, everything=False):
        self.words, self.fail, self.everything, self.calls = words, fail, everything, []
        self.view_examples = {}

    def covers(self, word, meaning_language="中文"):
        return self.everything or (any("가" <= ch <= "힣" for ch in word) and supports(meaning_language))

    def lookup(self, word, meaning_language="中文"):
        self.calls.append(word)
        if self.fail:
            raise DictError("词典 Key 不正确或还没生效，请在「设置」里检查")
        return self.words.get(word, [])

    def example(self, word, target_code, order, meaning_language="中文"):
        return self.view_examples.get((target_code, order), "")


@pytest.fixture
def template():
    return load_template("vocab_reading")


def card(template, word, meaning, sentence="", kind="word"):
    data = {"word": word, "surface": word, "kind": kind, "pos": "名", "meaning": meaning,
            "source_sentence": sentence}
    return Card(template.render_card_fields(data, {"source": "测试"}), data, "1", context={"source": "测试"})


def choices(*pairs):
    return json.dumps({"choices": [{"id": i, "sense": s} for i, s in pairs]})


def test_matches_glosses():
    pear = Sense(1, "", "梨", "梨树的果实。")
    assert matches("梨", pear) and matches("梨子", pear) and not matches("梨（苹果）", pear)
    assert matches("肚子；腹部", Sense(1, "", "肚子，腹部"))
    assert not matches("果实", pear)  # 只出现在解释里不算
    assert not matches("打开", Sense(1, "", "关，盖，合", "把打开的东西关上。"))  # 真实发生过：反义词被当成对上了
    assert not matches("船", pear) and not matches("苹果", pear)
    assert not matches("不可能", Sense(1, "", "可能"))
    assert not matches("not allowed", Sense(1, "", "allowed"))
    assert not matches("梨树", pear)
    assert not matches("梨，船", pear)


@pytest.mark.parametrize("given, dictionary", [
    ("历史记载的", "(与)历史无关的, (无)历史记载的"),
    ("再", "(不)再"),
    ("allowed", "(not) allowed"),
    ("可能", "（不）可能"),
    ("梨", "（梨）苹果"),
    ("苹果", "梨（水果，苹果，桃子）"),
])
def test_dictionary_parentheses_cannot_turn_a_wrong_gloss_into_a_match(given, dictionary):
    sense = Sense(1, "", dictionary)
    assert not matches(given, sense)
    assert matches(dictionary, sense)


def test_single_sense_word_is_verified_without_asking_the_model(template):
    cards = [card(template, "학교", "学校", "학교에 간다.")]
    llm = FakeLLM([])
    stats = check_meanings(cards, template, FakeDictionary(), llm)
    assert stats == {"verified": 1} and llm.calls == []
    assert cards[0].context["dict_check"]["status"] == "verified"


def _non_direct(words=WORDS):
    return {k: [replace(e, source="其他词典") for e in es] for k, es in words.items()}


def test_all_real_senses_pass_regardless_of_sentence(template):
    cards = [card(template, "배", m, "배를 깎아 먹었다.") for m in ("船", "梨", "肚子")]
    llm = FakeLLM([])
    assert check_meanings(cards, template, FakeDictionary(), llm) == {"verified": 3}
    assert [c.data["meaning"] for c in cards] == ["船", "梨", "肚子"]
    assert all(c.selected for c in cards) and not llm.calls


@pytest.mark.parametrize("meaning", ["苹果", "梨，苹果", "船（苹果）", "不可能"])
def test_unconfirmed_gloss_cannot_be_approved_by_model(template, meaning):
    candidate = card(template, "배", meaning)
    llm = FakeLLM([choices((0, 1))])
    check_meanings([candidate], template, FakeDictionary(), llm)
    assert not candidate.selected and candidate.data["meaning"] == meaning
    assert candidate.context["dict_check"]["status"] == "unmatched" and not llm.calls


def test_empty_gloss_uses_ranked_dictionary_sense_not_an_assumed_entry_number(template):
    # 故意打乱词典顺序、编号，词频只能重排真实候选。
    entries = [replace(e, sup_no=9) for e in reversed(BAE)]
    one, two = card(template, "배", ""), card(template, "배", "梨")
    check_meanings([one, two], template, FakeDictionary({"배": entries}), FakeLLM([]))
    assert one.selected and one.data["meaning"] == "船" and one.fields["Meaning"] == "名：船"
    assert one.context["dict_check"]["target_code"] == "2"
    assert two.selected and two.data["meaning"] == "梨"
    only = card(template, "배", "")
    check_meanings([only], template, FakeDictionary({"배": entries[:1]}), None)
    assert only.data["meaning"] == "梨"


def test_unrequested_ai_content_is_not_included_in_auto_selected_cards(make_pdf, template):
    sentence = "배를 깎아 먹었다."
    data = dict(word="배", meaning="梨", source_sentence=sentence, source_translation="编造",
                example="编造", example_translation="编造")
    llm = FakeLLM([json.dumps({"items": [data]})])
    result = run_generation(make_pdf([sentence + " 오늘 즐거운 하루였다."]), template, {}, llm, GenerateOptions(min_chars=3),
                            dictionary=FakeDictionary())
    assert len(llm.calls) == 1 and result.cards[0].selected
    assert "编造" not in str(result.cards[0].fields)


def test_optional_ai_sentence_or_translation_stays_for_review(template):
    c = card(template, "학교", "学校", "학교가 크다.")
    check_meanings([c], template, FakeDictionary(), None)
    llm = FakeLLM(replies([{"id": 0, "example": "학교는 작다.", "translation": "错误翻译"}]))
    settle_examples([c], template, FakeDictionary(), llm, params={"ai_example": True})
    assert not c.selected and c in meaning_check.pending_cards([c])
    assert c.context["dict_check"]["source"] and "AI" in c.context["dict_check"]["note"]


def test_cancel_between_example_batches_keeps_ai_text_out_of_anki(template):
    cards = [card(template, "학교", "学校") for _ in range(meaning_check.BATCH + 1)]
    check_meanings(cards, template, FakeDictionary(), None)
    cancel = threading.Event()
    llm = FakeLLM(replies([{"id": 0, "example": "학교는 작다.", "translation": "未核对的译文"}]))
    settle_examples(cards, template, FakeDictionary(), llm, params={"ai_example": True},
                    progress=lambda event: cancel.set(), cancel=cancel)
    assert len(llm.calls) == 1
    assert cards[0].data["example_translation"] == "未核对的译文"
    assert not cards[0].selected and cards[0].context["dict_check"]["manual_only"]


def test_book_with_no_printed_translation_fills_it_from_the_dictionary(make_pdf):
    book = load_template("vocab_book")
    llm = FakeLLM([json.dumps({"items": [{"word": "배", "meaning": ""}]})])
    result = run_generation(make_pdf(["배     단어 시험 자료입니다."]), book, {}, llm,
                            GenerateOptions(min_chars=3), dictionary=FakeDictionary())
    assert len(llm.calls) == 1
    assert result.cards[0].fields["Meaning"] == "船" and result.cards[0].selected


def test_word_substring_is_not_proof_of_a_book_entry(make_pdf):
    words = {"art": [Entry("4", "art", 0, "noun", [Sense(1, "art", "艺术")])]}
    llm = FakeLLM([json.dumps({"items": [{"word": "art", "meaning": "艺术"}]})])
    result = run_generation(make_pdf(["This is a shopping cart."]), load_template("vocab_book"), {}, llm,
                            GenerateOptions(min_chars=3), dictionary=FakeDictionary(words, everything=True))
    assert not any(c.selected for c in result.cards)


def test_uncertain_source_or_disabled_dictionary_never_auto_selects(template):
    suspect = card(template, "배", "船")
    suspect.data["ocr_suspect"] = "배→빼"
    near = replace(card(template, "배", "船"), grounding="approx")
    absent = card(template, "배", "船", "사과가 맛있다.")
    for c in [near, absent, suspect]:
        check_meanings([c], template, FakeDictionary(), None)
        assert not c.selected and c.context["dict_check"]["status"] == "ocr_suspect"
    stale = card(template, "배", "船")
    stale.context["dict_check"] = {"status": "verified"}
    check_meanings([stale], template, None, None)
    assert not stale.selected and stale.context["dict_check"]["status"] == "unchecked"


def test_slow_dictionary_can_overlap_without_swapping_words(template, tmp_path):
    from cardmaker.dictionary import Dictionaries, KrdictClient
    from test_dictionary import SAMPLE

    second = threading.Event()
    def fetch(params, timeout):
        if params["q"] == "배":
            assert second.wait(1)
        else:
            second.set()
        return SAMPLE

    client = KrdictClient("fake", cache_path=tmp_path / "words.db", fetch=fetch)
    cards = [card(template, "배", "船"), card(template, "배꼽", "肚脐")]
    stats = check_meanings(cards, template, Dictionaries(client), None)
    assert stats == {"verified": 2}
    assert [c.context["dict_check"]["target_code"] for c in cards] == ["17001", "17100"]


def test_wrong_headword_must_not_confirm_a_real_translation(template):
    c = card(template, "배", "苹果")
    check_meanings([c], template, FakeDictionary({"배": WORDS["사과"]}), None)
    assert not c.selected


def test_no_matching_sense_unchecks_the_card(template):
    words = {"사과": [Entry("5", "사과", 1, "명사", [Sense(1, "사과나무의 열매.")])]}
    cards = [card(template, "사과", "苹果", "사과를 샀다.")]
    llm = FakeLLM([])
    stats = check_meanings(cards, template, FakeDictionary(words), llm)
    assert stats == {"unchecked": 1} and llm.calls == []
    assert not cards[0].selected and cards[0].context["dict_check"]["status"] == "unchecked"


def test_unknown_words_phrases_and_non_korean_words(template):
    cards = [card(template, "지어낸단어", "编的"), card(template, "눈이 높다", "眼光高", "", kind="phrase"),
             card(template, "alleviate", "减轻", "…")]
    dictionary = FakeDictionary()
    stats = check_meanings(cards, template, dictionary, FakeLLM([]))
    assert stats == {"not_found": 1, "unchecked": 2} and dictionary.calls == ["지어낸단어", "눈이 높다"]  # 英文单词这里查不了
    assert [c.context["dict_check"]["status"] for c in cards] == ["not_found", "unchecked", "unchecked"]
    assert not any(c.selected for c in cards)  # 没核对过的卡不能默认进 Anki


def test_phrases_found_in_the_dictionary_are_checked_like_words(template):
    words = {"눈이 높다": [Entry("9", "눈이 높다", 0, "구", [Sense(1, "보는 수준이 높다.", "眼光高")])]}
    cards = [card(template, "눈이 높다", "眼光高", "그는 눈이 높다.", kind="phrase")]
    assert check_meanings(cards, template, FakeDictionary(words), FakeLLM([])) == {"verified": 1}
    assert cards[0].selected


def test_cancelled_check_leaves_nothing_selected(template):
    cancel = threading.Event()
    cancel.set()
    cards = [card(template, "학교", "学校", "학교에 간다.")]
    assert check_meanings(cards, template, FakeDictionary(), FakeLLM([]), cancel=cancel) == {"unchecked": 1}
    assert not cards[0].selected


def test_dictionary_failure_does_not_break_generation(template):
    cards = [card(template, "배", "梨", "배를 먹었다."), card(template, "학교", "学校", "학교에 간다.")]
    stats = check_meanings(cards, template, FakeDictionary(fail=True), FakeLLM([]))
    assert stats == {"error": 2}
    assert all(not c.selected and c.context["dict_check"]["status"] == "error" for c in cards)


def test_literal_match_does_not_require_a_model(template):
    cards = [card(template, "배", "梨", "배를 먹었다."), card(template, "사과", "香蕉", "사과를 먹었다.")]
    stats = check_meanings(cards, template, FakeDictionary(_non_direct()), FakeLLM(["不是 JSON"]))
    assert stats == {"verified": 1, "unmatched": 1}
    assert cards[0].selected and not cards[1].selected


def test_other_meaning_languages_are_held_for_review(template):
    cards = [card(template, "배", "과일의 하나", "배를 먹었다.")]
    assert check_meanings(cards, template, FakeDictionary(), FakeLLM([]), meaning_language="法语") == {"unchecked": 1}
    assert not cards[0].selected


def test_generation_with_dictionary_saves_check_results(make_pdf, template):
    sentence = "배를 깎아 먹었다."
    pdf = make_pdf([f"{sentence} 공유 경제가 빠르게 확산되고 있다."])
    item = {"word": "배", "surface": "배", "kind": "word", "pos": "名", "meaning": "船", "difficulty": "TOPIK 1级",
            "source_sentence": sentence}
    llm = FakeLLM([json.dumps({"items": [item]}, ensure_ascii=False), choices((0, 3))])
    store = TaskStore()
    result = run_generation(pdf, template, {}, llm, GenerateOptions(min_chars=5), store=store,
                            dictionary=FakeDictionary())
    assert result.cards[0].data["meaning"] == "船"
    assert "词典核对释义：一致 1" in result.summary_text()
    assert not result.check_usage.calls and len(llm.calls) == 1
    reloaded, _ = load_result(store, result.task_id)
    assert reloaded.cards[0].context["dict_check"]["status"] == "verified"
    assert reloaded.usage.total_tokens == store.get_task(result.task_id).total_tokens == 150


def test_english_definition_alone_cannot_verify_a_korean_gloss(template):
    bank = Entry("", "bank", 0, "noun", [Sense(1, "A financial institution.")], source=WIKTIONARY_NAME)
    c = card(template, "bank", "은행", "I put money in the bank.")
    llm = FakeLLM([choices((0, 1)), json.dumps({"results": [{"id": 0, "same": True}]})])
    stats = check_meanings([c], template, FakeDictionary({"bank": [bank]}, everything=True), llm, "韩语")
    assert stats == {"unchecked": 1} and not c.selected and not llm.calls


def test_later_homographs_are_not_crowded_out(monkeypatch):
    monkeypatch.setattr(meaning_check, "MAX_SENSES", 3)
    money = Entry("", "bank", 0, "noun", [Sense(1, "institution"), Sense(2, "branch"), Sense(3, "storage")])
    river = Entry("", "bank", 0, "noun", [Sense(1, "edge of a river")])
    assert [s.definition for _, s in pick_senses([money, river])] == ["institution", "branch", "edge of a river"]


def test_local_models_only_compare_literally(template):
    # 本地小模型选义项常选错：不请它选，也不让它改释义，对不上的只标出来
    class LocalLLM(FakeLLM):
        local = True

    cards = [card(template, "배", "船", "배를 깎아 먹었다."), card(template, "학교", "学校", "학교에 간다.")]
    llm = LocalLLM([])
    stats = check_meanings(cards, template, FakeDictionary(_non_direct()), llm)
    assert stats == {"verified": 2} and llm.calls == []
    assert all(c.selected for c in cards) and cards[0].data["meaning"] == "船"


# ---------------------------------------------------------------------- 释义定下来之后配例句、复查
def replies(*results):
    return [json.dumps({"results": r}) for r in results]


def test_conflict_never_gets_an_invented_example(template):
    c = card(template, "배", "手机", "배가 항구에 도착했다.")
    llm = FakeLLM([])
    check_meanings([c], template, FakeDictionary(), llm)
    settle_examples([c], template, FakeDictionary(), llm, params={"ai_example": True})
    assert not c.selected and c.data["meaning"] == "手机" and not llm.calls
    assert c.context["dict_check"]["target_code"] == "2"


def test_model_writes_the_example_from_the_settled_meaning_when_dictionary_has_none(template):
    cards = [card(template, "학교", "学校", "학교에 갔다.")]
    cards[0].context["dict_check"] = {"status": "verified", "sense": "학교 学校"}
    llm = FakeLLM(replies([{"id": 0, "example": "학교가 가깝다.", "translation": "学校很近。"}]))
    settle_examples(cards, template, FakeDictionary(), llm, params={"ai_example": True})
    assert cards[0].data["example"] == "학교가 가깝다." and cards[0].fields["ExampleLabel"] == "AI 例句"
    assert '"meaning": "学校"' in llm.calls[0][1]["content"]


def test_krdict_example_comes_from_the_detail_lookup(template):
    dictionary = FakeDictionary()
    dictionary.view_examples[("4", 1)] = "학교에 다닌다."
    cards = [card(template, "학교", "学校", "학교에 갔다.")]
    cards[0].context["dict_check"] = {"status": "verified", "target_code": "4", "sense_order": 1}
    settle_examples(cards, template, dictionary, FakeLLM(replies([{"id": 0, "translation": "上学。"}])),
                    params={"ai_example": True})
    assert cards[0].data["example"] == "학교에 다닌다."


def test_dictionary_example_without_the_word_is_ignored(template):
    cards = [card(template, "학교", "学校", "학교에 갔다.")]
    cards[0].context["dict_check"] = {"status": "verified", "example": "아무 상관 없는 문장."}
    llm = FakeLLM(replies([{"id": 0, "example": "학교가 크다.", "translation": "学校大。"}]))
    settle_examples(cards, template, FakeDictionary(), llm, params={"ai_example": True})
    assert cards[0].data["example"] == "학교가 크다."


def test_book_example_is_kept_without_calling_the_model():
    book = load_template("vocab_book")
    data = {"word": "postpone", "pos": "v.", "meaning": "연기하다", "book_example": "The event was postponed."}
    cards = [Card(book.render_card_fields(data, {"source": "测试"}), data, "1", context={"source": "测试"})]
    llm = FakeLLM([])
    settle_examples(cards, book, FakeDictionary(everything=True), llm)
    assert not llm.calls and cards[0].fields["ExampleLabel"] == "教材例句" and cards[0].selected


def test_examples_are_skipped_when_the_option_is_off(template):
    cards = [card(template, "학교", "学校", "학교에 갔다.")]
    llm = FakeLLM([])
    settle_examples(cards, template, FakeDictionary(), llm, params={"ai_example": False})
    assert "example" not in cards[0].data and not llm.calls


def test_extraction_prompt_no_longer_asks_for_examples(template):
    fmt = template.output_format(template.resolve_params({"ai_example": True}))
    assert '"example"' not in fmt and '"ai_example"' not in load_template("vocab_book").output_format({})


def test_word_missing_from_the_dictionary_is_reported_and_unchecked(template):
    """OCR 把 book 认成 buuk：词典查不到，取消勾选并说明原因，不让模型猜。"""
    cards = [card(template, "buuk", "书", "I read a buuk.")]
    llm = FakeLLM([])
    check_meanings(cards, template, FakeDictionary({}, everything=True), llm)
    check = cards[0].context["dict_check"]
    assert not cards[0].selected and check["status"] == "not_found" and "OCR" in check["note"] and not llm.calls


def test_native_dictionary_only_confirms_real_definitions(template):
    words = {"절감하다": [Entry("2", "절감하다", 2, "동사", [Sense(1, "아껴서 줄이다.", native=True)])]}
    cards = [card(template, "절감하다", "아껴서 줄이다."), card(template, "절감하다", "손잡이를 잡다.")]
    assert check_meanings(cards, template, FakeDictionary(words), None, "韩语") == {"verified": 1, "unmatched": 1}
    assert cards[0].selected and not cards[1].selected


def test_examples_in_the_meaning_language_are_not_translated(template):
    cards = [card(template, "방치되다", "내버려 두어지다.", "차는 주차장에 방치되기 마련이다."),
             card(template, "완화하다", "덜하게 하다.", "체증을 완화하는 데 도움이 된다.")]
    cards[0].context["dict_check"] = {"status": "verified", "example": "건물들이 몇 달째 방치되어 있다."}
    written = json.dumps({"results": [{"id": 1, "example": "통증을 완화하는 약이다.", "translation": "통증을 완화하는 약이다."}]},
                         ensure_ascii=False)
    llm = FakeLLM([written])
    settle_examples(cards, template, FakeDictionary(), llm, "韩语", {"ai_example": True})
    assert len(llm.calls) == 1 and "방치되다" not in llm.calls[0][1]["content"]  # 词典例句不用再问模型
    assert cards[0].data["example_translation"] == "" and cards[0].data["example_source"] == "dict"
    assert cards[1].data["example"] == "통증을 완화하는 약이다." and cards[1].data["example_translation"] == ""


@pytest.mark.parametrize("language,guess", [("韩语", "연루하다"), ("中文", "牵连")])
def test_ai_translated_meaning_cannot_approve_itself(template, language, guess):
    postpone = Entry("", "postpone", 0, "verb", [Sense(1, "To delay an event.")], source=WIKTIONARY_NAME)
    candidate = card(template, "postpone", guess, "The event was postponed.")
    llm = FakeLLM([choices((0, 1)), json.dumps({"results": [{"id": 0, "same": True}]})])
    check_meanings([candidate], template, FakeDictionary({"postpone": [postpone]}, everything=True), llm, language)
    assert not candidate.selected and not llm.calls and candidate.data["meaning"] == guess


def test_only_real_character_errors_count_as_ocr_typos():
    for noise in ("@→[动]", "③→", "1→/", "]→□", "園→□", "0017→0177", "올해연세가→올해 연세가", "市 场→市场", "@→; 1→/"):
        assert real_typos(noise) == "", noise
    assert real_typos("빛기→빚기") == "빛기→빚기"
    assert real_typos("@→; 늦게일어나서→늦게 일어나서; 아晋니다→아픕니다") == "아晋니다→아픕니다"


def test_word_without_a_sentence_is_verified_when_the_meaning_is_a_real_sense(template):
    near = {"가깝다": [Entry("1", "가깝다", 0, "형용사", [Sense(1, "거리가 짧다.", "近"), Sense(2, "친하다.", "亲近，密切")])]}
    hit, miss = card(template, "가깝다", "近"), card(template, "가깝다", "手机")
    llm = FakeLLM([choices((0, 0))])
    assert check_meanings([hit, miss], template, FakeDictionary(near), llm) == {"verified": 1, "unmatched": 1}
    assert hit.selected and not miss.selected and miss.data["meaning"] == "手机" and not llm.calls


def test_bad_ocr_page_holds_accidental_hits(template):
    """整页一半以上词典查不到时，同页撞上真词的卡也取消勾选并标为疑似 OCR 错字。"""
    bad_page = [card(template, "오타단어", "假词"), card(template, "잘못됨", "错词"),
                card(template, "학교", "学校"), card(template, "배", "梨")]
    good_page = [replace(card(template, "없는말", "假词"), page_label="2"),
                 replace(card(template, "학교", "学校"), page_label="2"),
                 replace(card(template, "사과", "苹果"), page_label="2")]
    stats = check_meanings(bad_page + good_page, template, FakeDictionary(), FakeLLM([choices((0, 0))]))
    assert +stats == {"not_found": 3, "ocr_suspect": 2, "verified": 2} and stats["corrected"] == 0
    assert all(not c.selected and c.context["dict_check"]["status"] == "ocr_suspect" for c in bad_page[2:])
    assert all(c.selected and c.context["dict_check"]["status"] == "verified" for c in good_page[1:])


def test_space_word_counts_as_phrase_without_kind_field():
    book = load_template("vocab_book")
    make = lambda w, m: Card(book.render_card_fields({"word": w, "pos": "", "meaning": m, "book_example": ""}, {}),
                             {"word": w, "pos": "", "meaning": m, "book_example": ""}, "1")
    phrase, typo = make("시간을 내다", "(To make time)"), make("순음장다", "错误")
    stats = check_meanings([phrase, typo], book, FakeDictionary(), FakeLLM([]))
    assert stats == {"unchecked": 1, "not_found": 1}
    assert phrase.context["dict_check"]["status"] == "unchecked" and "短语" in phrase.context["dict_check"]["note"]
    assert typo.context["dict_check"]["status"] == "not_found"


def test_all_bracketed_gloss_keeps_inner_text(template):
    words = {
        "기억하다": [Entry("", "기억하다", 0, "verb", [Sense(1, "", "to remember")], source=WIKTIONARY_NAME)],
        "성실하다": [Entry("", "성실하다", 0, "adj", [Sense(1, "", "conscientious")], source=WIKTIONARY_NAME)],
    }
    remember, sincere = card(template, "기억하다", "(To remember)"), card(template, "성실하다", "(To be sincere)")
    stats = check_meanings([remember, sincere], template, FakeDictionary(words, everything=True),
                           FakeLLM([choices((0, 0))]), "英语")
    assert stats == {"verified": 1, "unmatched": 1}
    assert remember.selected and remember.data["meaning"] == "(To remember)"
    assert not sincere.selected and sincere.data["meaning"] == "(To be sincere)"
    assert matches("（记住）", Sense(1, "", "记住"))


def test_unconfirmed_synonym_is_preserved_as_a_draft(template):
    words = {"认真": [Entry("1", "认真", 0, "형용사", [Sense(1, "성실한", "성실한")], source=KOWIKT_NAME)]}
    cards = [card(template, "认真", "진지하다")]
    llm = FakeLLM([choices((0, 1))])
    stats = check_meanings(cards, template, FakeDictionary(words, everything=True), llm, "韩语")
    assert stats == {"unmatched": 1} and not cards[0].selected
    assert cards[0].data["meaning"] == "진지하다" and not llm.calls


def test_no_matching_sense_preserves_original_for_review(template):
    """没有原句又没有匹配的义项时，不猜第一项。"""
    words = {"generous": [Entry("1", "generous", 0, "adj.", [Sense(1, "a. 慷慨的, 大方的", "慷慨的, 大方的")],
                                source=ECDICT_NAME)]}
    cards = [card(template, "generous", "吝啬的")]
    llm = FakeLLM([choices((0, 0))])
    stats = check_meanings(cards, template, FakeDictionary(words, everything=True), llm, "中文")
    assert stats == {"unmatched": 1} and not cards[0].selected
    assert cards[0].data["meaning"] == "吝啬的"
