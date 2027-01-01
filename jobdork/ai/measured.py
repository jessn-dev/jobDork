"""
jobdork.ai.measured
===================
Local models that did badly when measured, and what to say to someone who
picked one. The numbers are docs/AI-MODELS.md's: a model goes in here only
once it is in that page's tables or text, never on a hunch.

A user saw over 25% unsupported claims with gpt-oss:20b as both reader and
checker (2026-11-05), and nothing on the page said the model was the reason.
"""

from __future__ import annotations

BEST_READER, BEST_CHECKER = "gemma4:26b", "qwen3.8:27b"

# Share of a reader's claims that were unsupported, above the 10% the
# Dashboard shows in red. All checked by BEST_CHECKER.
READERS = {"phi4:14b": 13.0, "mistral-small3.2:24b": 13.9, "llama3.1:8b": 14.3,
           "gpt-oss:20b": 14.9, "qwen3:30b": 18.4}
BEST_RATE = 2.9

CHECKERS = {
    "gpt-oss:20b": "it rejected claims that were true",
    "bespoke-minicheck": "it passed claims that were made up",
    "llama3.2:3b": "it flagged nearly everything",
    "phi4:14b": "it flagged nearly everything",
}

# What a name with no size means in Ollama's library.
_BARE = {"gpt-oss": "gpt-oss:20b", "phi4": "phi4:14b", "llama3.1": "llama3.1:8b",
         "llama3.2": "llama3.2:3b", "mistral-small3.2": "mistral-small3.2:24b"}


def _find(model: str, table: dict):
    """The measured entry for a model name: itself, or a build of it
    (`gpt-oss:20b-q8`). Another size is another model, and not measured."""
    name = (model or "").strip().lower().removesuffix(":latest")
    name = _BARE.get(name, name)
    return next((table[known] for known in table
                 if name == known or name.startswith((known + "-", known + ":"))), None)


def note(role: str, provider: str, model: str) -> str:
    """What to say about `model` as a "reader" or "checker"; "" when nothing."""
    if provider != "ollama":
        return ""                # no hosted model has been measured yet
    if role == "reader":
        rate = _find(model, READERS)
        return "" if rate is None else (
            f"When we measured {model}, {rate:g}% of what it said was not in the resume or "
            f"the advert, against {BEST_RATE:g}% for {BEST_READER}. Use {BEST_READER} if your "
            "computer can run it.")
    why = _find(model, CHECKERS)
    return "" if why is None else (
        f"When we measured {model} as a checker, {why}, so its hallucination rate cannot be "
        f"relied on. Use {BEST_CHECKER} if your computer can run it.")


def notes(cfg) -> list[str]:
    """The same for every reader and checker chosen, for the Dashboard."""
    found = [note(role, line.provider, line.model)
             for role, lines in (("reader", cfg.llm.readers), ("checker", cfg.llm.checkers))
             for line in lines]
    return [n for n in dict.fromkeys(found) if n]
