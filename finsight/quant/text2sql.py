"""Question -> SQL with an LLM (base, fine-tuned or hosted), using the same prompt as the fine-tune."""

from __future__ import annotations

import re

from finsight.llm import complete_text
from finsight.quant.sql import schema_prompt


def extract_sql(reply: str) -> str:
    """The SQL statement in a model reply: code fences removed, from the first SELECT/WITH, one statement."""
    t = re.sub(r"```(?:sql|postgresql)?", "", reply, flags=re.I).strip()
    m = re.search(r"\b(select|with)\b", t, flags=re.I)
    if not m:
        return t
    t = t[m.start():]
    return t.split(";")[0].strip()


def generate_sql(question: str, provider: str = "ollama", model: str | None = None) -> tuple[str, float]:
    """(SQL, seconds). For qwen3 via Ollama thinking is off and any <think> block is removed."""
    prompt = question + (" /no_think" if provider == "ollama" and (model or "").startswith("qwen3") else "")
    text, rep = complete_text(schema_prompt(), prompt, provider=provider, model=model, max_tokens=400)
    return extract_sql(text), rep.seconds
