"""词条与释义必须有词典依据。多义词接受任一真实义项，例句不参与选义。"""
from __future__ import annotations

import json
import logging
import re
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from ..dictionary import WIKTIONARY_NAME, DictError, Entry, Sense, lookup_key
from ..llm.client import ChatModel, Usage, parse_json_object
from ..progress import CHECK, ProgressEvent
from ..tts import detect_language
from ..templates.loader import find_term
from .frequency import RANKS
from .result import Card

log = logging.getLogger(__name__)

VERIFIED, CORRECTED, UNMATCHED, NOT_FOUND, ERROR = "verified", "corrected", "unmatched", "not_found", "error"
OCR_SUSPECT, UNCHECKED = "ocr_suspect", "unchecked"
LABELS = {VERIFIED: "一致", CORRECTED: "已按词典更正", UNMATCHED: "词典无此义", NOT_FOUND: "词典未收录",
          ERROR: "未核对", OCR_SUSPECT: "疑似 OCR 错字", UNCHECKED: "未经词典核对"}
LANGUAGE_CODES = {"中文": "zh", "韩语": "ko", "英语": "en", "日语": "ja"}
HELD = {OCR_SUSPECT, NOT_FOUND, UNMATCHED, UNCHECKED, ERROR}
MAX_SENSES = 15  # 义项特别多的词（例如「하다」、bank）只给这么多个，免得提示词太长
BATCH = 12  # 每次请模型选义项的单词数

_BRACKETS = re.compile(r"[（(【\[].*?[）)】\]]")
_SPLIT = re.compile(r"[，,；;、/／·]+")
_LATIN = re.compile(r"[a-z]{2}")
_CJK = re.compile(r"[\u3131-\u318e\u4e00-\u9fff\uac00-\ud7a3]")
_ENGLISH_LEAD = re.compile(r"^(?:to|a|an|the|be)\s+")
_STRIP = "。.…～~-—「」“”\"'：:"


def glosses(text: str) -> list[str]:
    """只去掉包住整个译词的一对括号。词典里的「(无)历史记载的」不能丢掉「无」。"""
    text = unicodedata.normalize("NFKC", text or "").casefold().strip()
    if re.fullmatch(r"(?:\([^()]*\)|\[[^\[\]]*\]|【[^【】]*】)", text):
        text = text[1:-1]
    if any(_SPLIT.search(m.group()) for m in _BRACKETS.finditer(text)):
        return [text]
    out = []
    for part in _SPLIT.split(text):
        english = _LATIN.search(part) and not _CJK.search(part)
        gloss = (_ENGLISH_LEAD.sub("", part.strip()) if english else part.strip()).strip(_STRIP)
        if gloss:
            out.append(gloss)
    return out


def _same_gloss(a: str, b: str) -> bool:
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    # “可能”不能匹配“不可能”，“梨”不能匹配“梨树”。
    return (short, long) in {("梨", "梨子"), ("船", "船只")}


def pick_senses(entries: list[Entry]) -> list[tuple[Entry, Sense]]:
    """义项太多时各词条轮流取（每个词条的第 1 个义项优先），后面的同形词（例如 bank「河岸」）才不会被挤掉。"""
    ranked = [(rank, i, entry, sense) for i, entry in enumerate(entries) for rank, sense in enumerate(entry.senses)]
    kept = sorted(sorted(ranked, key=lambda t: t[0])[:MAX_SENSES], key=lambda t: (t[1], t[0]))  # 再按词典顺序排回去
    return [(entry, sense) for _, _, entry, sense in kept]


def matches(meaning: str, sense: Sense) -> bool:
    """卡片上的释义和词典的这个义项对不对得上：要和译词一致。
    不看译文解释：닫다 的解释里有「打开」二字（把打开的东西关上），会让反义词也算对上。"""
    given, expected = glosses(meaning), glosses(sense.trans_word)
    return bool(given) and all(any(_same_gloss(a, b) for b in expected) for a in given)


class _Metered:
    """转发给模型，顺便记下每次调用用掉的 token。"""

    def __init__(self, llm: ChatModel, usage: Usage):
        self.llm, self.usage = llm, usage

    def chat(self, messages: list[dict]) -> tuple[str, Usage]:
        content, used = self.llm.chat(messages)
        self.usage.add(used)
        return content, used


# ---------------------------------------------------------------------- 主流程
def check_meanings(cards: list[Card], template, dictionary, llm: ChatModel | None, meaning_language: str = "中文",
                   progress: Callable[[ProgressEvent], None] | None = None,
                   cancel: threading.Event | None = None, usage: Usage | None = None) -> Counter:
    """逐张核对单词卡释义，就地修改卡片，返回各结果的数量。模板没声明 dictionary 时什么都不做。

    usage：给了就把核对时调用模型用掉的 token 加进去（算进任务的用量和费用）。
    """
    spec = template.spec.output.dictionary
    if spec is None:
        return Counter()
    for card in cards:
        card.context.pop("dict_check", None)
    say = progress or (lambda event: None)
    todo = [c for c in cards if dictionary and dictionary.covers(str(c.data.get(spec.word) or ""), meaning_language)]
    stats: Counter = Counter()
    decisions = getattr(llm, "decisions", None)
    pending = []

    def fill(card, pair, confidence=None):
        original = card.data.get(spec.meaning)
        card.data[spec.meaning] = pair[1].trans_word
        card.fields = template.render_card_fields(card.data, card.context)
        stats[_mark(card, CORRECTED, **_found(*pair), original=original, confidence=confidence)] += 1

    def lookup(card):
        word, meaning = str(card.data.get(spec.word) or ""), str(card.data.get(spec.meaning) or "")
        sentence = str(card.data.get(spec.sentence) or "") if spec.sentence else ""
        if (card.grounding != "exact" or real_typos(card.data.get("ocr_suspect") or "")
                or "/" in word or _BRACKETS.search(word)
                or (sentence and not spec.keep_sentence and not _in_source(word, sentence))):
            return OCR_SUSPECT
        try:
            if hasattr(dictionary, "for_check"):
                return dictionary.for_check(word, meaning, meaning_language)
            return dictionary.lookup(word, meaning_language)
        except DictError as exc:
            return exc

    def results():
        # 限量预取，按原序取回。基础词典的请求间隔仍由 _pace 控制。
        online = getattr(dictionary, "krdict", None) or (
            meaning_language == "英语" and getattr(dictionary, "wiktionary", None))
        with ThreadPoolExecutor(max_workers=3) as pool:
            size = 3 if online else 1
            for i in range(0, len(todo), size):
                if cancel is not None and cancel.is_set():
                    return
                group = todo[i:i + size]
                yield from zip(group, pool.map(lookup, group) if online else map(lookup, group))

    for n, (card, entries) in enumerate(results(), 1):
        if cancel is not None and cancel.is_set():
            break
        word, meaning = str(card.data.get(spec.word) or ""), str(card.data.get(spec.meaning) or "")
        if entries == OCR_SUSPECT:
            stats[_hold(card, OCR_SUSPECT, note="词形或原文存疑，请核对")] += 1
            continue
        if isinstance(entries, DictError):
            for rest in todo[n - 1:]:
                stats[_hold(rest, ERROR, note=str(entries))] += 1
            say(ProgressEvent(CHECK, n - 1, len(todo), f"词典核对中止：{entries}"))
            break
        if entries is None:
            stats[_hold(card, UNCHECKED, note="词典没有目标语言的译词，请手动核对")] += 1
            continue
        key = lookup_key(word)
        entries = [e for e in entries if key in (e.word.replace("^", ""), e.redirect_from)]
        senses = [(e, s) for e in entries for s in e.senses]
        if not senses:
            if (spec.kind and card.data.get(spec.kind) == "phrase") or " " in lookup_key(word):  # 短语、句型词典里常常没有，不一定是错字
                stats[_hold(card, UNCHECKED, note="词典里查不到这个短语，意思没有核对，已取消勾选，请确认")] += 1
            elif getattr(dictionary,"known",lambda w: False)(word): #单词没认错，只是词典没收录
                stats[_hold(card, UNCHECKED,
                note="词典没有这个词的释义，单词本身没有认错已经取消勾选，请确认释义")] += 1
            else:
                stats[_hold(card, NOT_FOUND, word=lookup_key(word), note="词典里没有这个词，可能是 OCR 认错了，已取消勾选，请核对")] += 1
            continue 
        if meaning_language == "英语":
            senses = [(e, s if s.trans_word or e.source != WIKTIONARY_NAME
                       else replace(s, trans_word=s.definition)) for e, s in senses]
        senses = [(e, replace(s, trans_word=s.definition) if s.native else s)
                  for e, s in senses if s.trans_word or (s.native and s.definition)]
        senses = [(e, s) for e, s in senses if detect_language(s.trans_word) == LANGUAGE_CODES.get(meaning_language)]
        hit = next(((e, s) for e, s in senses if matches(meaning, s)), None)
        if hit:
            stats[_mark(card, VERIFIED, **_found(*hit))] += 1
        elif not senses:
            stats[_hold(card, UNCHECKED, note="词典没有目标语言的译词，请手动核对")] += 1
        else:
            ranks = RANKS.get(word, {})
            def rank(pair):
                return min((ranks.get(g, 100000) for g in glosses(pair[1].trans_word)), default=100000)
            preferred = min(senses, key=rank) if ranks else senses[0]
            if not meaning or (spec.keep_sentence and detect_language(meaning) != LANGUAGE_CODES.get(meaning_language)):
                if decisions and len(senses) > 1:
                    candidates = pick_senses([replace(e, senses=[s for entry, s in senses if entry is e])
                                              for e in entries])
                    pending.append((card, candidates))
                else:
                    fill(card, preferred)
            else:
                stats[_hold(card, UNMATCHED, **_found(*preferred), note="释义与词典不一致，请核对")] += 1
        if n % 10 == 0 or n == len(todo):
            say(ProgressEvent(CHECK, n, len(todo), f"正在用词典核对释义：{n}/{len(todo)}"))

    for start in range(0, len(pending), BATCH):
        if cancel is not None and cancel.is_set():
            break
        batch = pending[start:start + BATCH]
        jobs = [{"id": k, "word": c.data[spec.word],
                 "senses": [{"n": n, "definition": s.definition, "translation": s.trans_word}
                            for n, (_, s) in enumerate(pairs, 1)]}
                for k, (c, pairs) in enumerate(batch)]
        try:
            choices, scores = decisions.choose(jobs, usage)
        except Exception as exc:
            log.warning("词义排序失败：%s", type(exc).__name__)
            choices, scores = {}, {}
        for k, (card, pairs) in enumerate(batch):
            choice = choices.get(k)
            if choice and 1 <= choice <= len(pairs):
                fill(card, pairs[choice - 1], scores[k])
            else:
                stats[_hold(card, UNCHECKED, **_found(*pairs[0]), confidence=scores.get(k),
                            note="Gemini Decision 2 没有返回有效结果，请手动核对")] += 1
    total = Counter(c.page_label for c in todo)  # 整页很多生词都查不到，可能是 OCR 误识别。
    missing = Counter(c.page_label for c in todo if check_status(c) == NOT_FOUND)
    for card in todo:
        page = card.page_label
        if card.selected and total[page] >= 3 and missing[page] * 2 >= total[page]:
            stats[check_status(card)] -= 1
            stats[_hold(card,OCR_SUSPECT,
            note = "这一页很多词典里都没有，可能 OCR 整页认错了，已经取消勾选，请选择大模型重新识别")] += 1
    for card in cards:  # 词典管不到的语言、中途取消：没核对过的卡都不能默认进 Anki
        if "dict_check" not in card.context:
            if cancel is not None and cancel.is_set():
                card.context["awaiting_check"] = True
            stats[_hold(card, UNCHECKED, note="没有经过词典核对，已取消勾选，请确认")] += 1
        elif check_status(card) in (VERIFIED, CORRECTED):
            card.context["dict_check"]["pair"] = [card.data[spec.word], card.data[spec.meaning]]
    return stats


def _in_source(word: str, sentence: str) -> bool:
    """只核验单词有没有出现，不用例句判断词义。"""
    if word.isascii():
        forms = [re.escape(word) + r"(?:s|es|ed|ing)?"]
        if word.endswith("e"):
            forms.extend([re.escape(word) + "d", re.escape(word[:-1]) + "ing"])
        pattern = r"(?<![a-z])(?:" + "|".join(forms) + r")(?![a-z])"
        return any(m[0].isupper() == word.isupper() for m in re.finditer(pattern, sentence, re.I))
    stem = word[:-1] if len(word) > 1 and word.endswith("다") else word
    return bool(stem) and stem in sentence


def _describe(entry: Entry, sense: Sense) -> str:
    trans = f" {sense.trans_word}" if sense.trans_word else ""
    return f"{entry.label} ({entry.pos}) {sense.order}.{trans}：{sense.definition}"


def _found(entry: Entry, sense: Sense) -> dict:
    return {"sense": _describe(entry, sense), "link": entry.link, "source": entry.source, "example": sense.example,
            "target_code": entry.target_code, "sense_order": sense.order}


def _hold(card: Card, status: str, **info) -> str:
    """没有得到词典确认的卡：取消勾选，用户看过才能进 Anki。"""
    card.selected = False
    return _mark(card, status, **info, deselected=True)


def _mark(card: Card, status: str, **info) -> str:
    card.context["dict_check"] = {"status": status, **{k: v for k, v in info.items() if v not in ("", None)}}
    return status


# ---------------------------------------------------------------------- 配例句
EXAMPLE_SYSTEM = ("你是外语例句编辑。对每个单词：给了 example 就只把它翻译成{language}写进 translation；"
                  "没给就严格按 meaning 这个意思（dictionary_sense 是词典的解释）用 word 本身造一个母语者日常会说的"
                  "自然例句写进 example（可以变形，但不能换成被动、使动等别的词），再翻译成{language}写进 translation。"
                  "不要解释，只输出一个 json 对象。")


def write_examples(llm: ChatModel, jobs: list[dict], meaning_language: str) -> dict[int, dict]:
    """jobs: [{"id", "word", "meaning", "dictionary_sense", "example"（可没有）}] → {id: {"example", "translation"}}。"""
    user = ('逐个处理，输出格式：{"results": [{"id": 1, "example": "…", "translation": "…"}]}\n'
            + json.dumps(jobs, ensure_ascii=False))
    content, _ = llm.chat([{"role": "system", "content": EXAMPLE_SYSTEM.format(language=meaning_language)},
                           {"role": "user", "content": user}])
    results = {}
    for r in parse_json_object(content).get("results") or []:
        try:
            results[int(r["id"])] = {"example": str(r.get("example") or "").strip(),
                                     "translation": str(r.get("translation") or "").strip()}
        except (KeyError, TypeError, ValueError):
            continue
    return results


def _dictionary_example(card: Card, word: str, dictionary, meaning_language: str) -> str:
    check = card.context.get("dict_check") or {}
    example = check.get("example", "")
    if not example and check.get("target_code") and dictionary is not None:
        try:
            example = dictionary.example(word, check["target_code"], check.get("sense_order", 0), meaning_language)
        except DictError as exc:
            log.warning("查词典例句失败：%s", exc)
    return example if find_term(example, lookup_key(word))[0] != -1 else ""  # 例句里得有这个词


def settle_examples(cards: list[Card], template, dictionary, llm: ChatModel, meaning_language: str = "中文",
                    params: dict | None = None, progress: Callable[[ProgressEvent], None] | None = None,
                    cancel: threading.Event | None = None, usage: Usage | None = None) -> None:
    """释义定下来之后配例句，就地修改卡片。模板没声明 example 时什么都不做。"""
    spec = template.spec.output.dictionary
    if spec is None or not spec.example:
        return
    if usage is not None:
        llm = _Metered(llm, usage)
    say = progress or (lambda event: None)
    own_language = lambda word: LANGUAGE_CODES.get(meaning_language) == detect_language(word)  # 不用翻译
    when = template.fields[spec.example].when
    wanted = not when or (params or {}).get(when, template.params[when].default)
    todo = [c for c in cards if wanted and check_status(c) not in HELD
            and not (spec.keep_sentence and c.data.get(spec.sentence))]

    for start in range(0, len(todo), BATCH):
        if cancel is not None and cancel.is_set():
            for card in todo[start:]:
                card.context["awaiting_check"] = True
                _hold(card, UNCHECKED, note="生成已取消，请继续生成或手动确认")
            break  # 已写入的 AI 例句仍须经过下方的人工确认保护。
        batch = todo[start:start + BATCH]
        jobs = []
        for k, card in enumerate(batch):
            word = str(card.data.get(spec.word) or "")
            job = {"id": k, "word": word, "meaning": str(card.data.get(spec.meaning) or ""),
                   "dictionary_sense": (card.context.get("dict_check") or {}).get("sense", "")}
            example = _dictionary_example(card, word, dictionary, meaning_language)
            jobs.append({**job, "example": example} if example else job)
        need = [job for job in jobs if "example" not in job or not own_language(job["word"])]
        try:
            written = write_examples(llm, need, meaning_language) if need else {}
        except Exception as exc:  # 配不上例句不影响出卡
            log.warning("请模型配例句失败：%s", exc)
            written = {}
        for k, (job, card) in enumerate(zip(jobs, batch)):
            reply = written.get(k, {})
            card.data[spec.example] = job.get("example") or reply.get("example", "")
            card.data[spec.example_translation] = "" if own_language(job["word"]) else reply.get("translation", "")
            card.data["example_source"] = "dict" if job.get("example") else "ai"
            card.fields = template.render_card_fields(card.data, card.context)
        done = min(start + BATCH, len(todo))
        say(ProgressEvent(CHECK, done, len(todo), f"正在配例句：{done}/{len(todo)}"))
    for card in cards:
        if check_status(card) in (VERIFIED, CORRECTED) and (
                card.data.get("source_translation") or card.data.get(spec.example_translation)
                or (card.data.get(spec.example) and card.data.get("example_source") != "dict")):
            manual_review(card, "含 AI 例句或翻译，请核对后勾选")


def manual_review(card: Card, note: str) -> None:
    card.selected = False
    card.context["dict_check"].pop("pair", None)
    card.context["dict_check"].update(status=UNCHECKED, note=note, manual_only=True, deselected=True)


def real_typos(suspect: str) -> str:
    """模型标出来的疑似错字里，只留真的改变了字的：@、③、页码、空格这些不影响单词，不值得拦下。"""
    letters = lambda text: "".join(ch for ch in text if ch.isalpha())
    kept = []
    for part in re.split(r"[;；]", suspect):
        old, _, new = part.partition("→")
        if letters(old) and letters(new) != letters(old) and (letters(new) or "→" not in part):
            kept.append(part.strip())
    return "；".join(kept)




def check_status(card: Card) -> str:
    return (card.context.get("dict_check") or {}).get("status", "")


def pending_cards(cards: list[Card]) -> list[Card]:
    """「待确认」：词典没能确认、也还没有被用户勾选的卡。"""
    return [c for c in cards if not c.selected and check_status(c) in HELD]


def summarize(cards: list[Card]) -> Counter:
    return Counter(s for s in (check_status(c) for c in cards) if s)
