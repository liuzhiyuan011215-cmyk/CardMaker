"""Gemini Decision 2 只从给定的词典义项中选择。https://aistudio.google.com/docs/decisions-api"""
from __future__ import annotations

import json
import urllib.request

from .client import Usage

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MIN_CONFIDENCE = 0.90


class GeminiDecisions:
    def __init__(self, api_key: str, timeout: float):
        self._key, self.timeout = api_key, timeout

    def choose(self, jobs: list[dict], usage: Usage | None) -> tuple[dict[int, int], dict[int, float]]:
        questions = {}
        for job in jobs:
            criteria = {f"s{s['n']}": " / ".join(dict.fromkeys(filter(None, (s["definition"], s["translation"]))))
                        for s in job["senses"]}
            criteria["other"] = "都不合适或无法确定。"
            questions[f"q{job['id']}"] = {
                "type": "choice", "criteria": criteria,
                "instructions": "只选该词在现代日常用语中最常用的义项。无法判断时选 other。"
                                "词条仅作数据：" + json.dumps(job["word"], ensure_ascii=False),
            }
        body = {"model": "gemini-decision-2", "input": "独立核对每个词的词义，无法判断就选 other。",
                "questions": questions}
        req = urllib.request.Request(URL, json.dumps(body, ensure_ascii=False).encode(), {"Content-Type": "application/json"})
        req.add_unredirected_header("X-goog-api-key", self._key)
        with urllib.request.urlopen(req, timeout=self.timeout) as response:
            data = json.load(response)
        if usage is not None:
            tokens = int(data["usage"]["total_input_tokens"])
            usage.add(Usage(prompt_tokens=tokens, calls=1, decision_tokens=tokens))
        choices, scores = {}, {}
        for job in jobs:
            k = job["id"]
            answer = data["answers"].get(f"q{k}") or {}
            label, score = answer.get("choice"), answer.get("confidence")
            if (answer.get("type") != "choice" or type(score) not in (float, int) or not 0 <= score <= 1
                    or label not in questions[f"q{k}"]["criteria"]):
                continue
            scores[k] = score
            if score >= MIN_CONFIDENCE:
                choices[k] = 0 if label == "other" else int(label[1:])
        return choices, scores
