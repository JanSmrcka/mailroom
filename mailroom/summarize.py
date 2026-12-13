"""Sorting e-mails with the model: batches that fit the context, reply checks and merging results."""

from __future__ import annotations


from . import llm, prompts
from .text import error_line

# lists; each received e-mail must end up in exactly one of them
PLACES = ("action_items", "important", "fyi")


def summarize(messages: list[dict], cfg: dict, singly: bool = False) -> dict:
    """Result has keys per prompts.SCHEMA; each item refers to an e-mail by its position
    in `messages` (from 1), and that reference is verified. Received messages the model
    skipped are asked about once more, separately.

    `singly` = the batch already failed repeatedly: each message goes to the model alone and
    the one that fails stays unsorted (storing puts it under „read this“) – so one e-mail
    doesn't stop processing of the others."""
    system = prompts.digest_system(cfg)
    numbered = list(enumerate(messages, 1))
    result = {key: [] for key in prompts.SCHEMA["required"]}
    if singly:
        for pair in numbered:
            try:
                _sort(cfg, system, [pair], result)
            except llm.Unavailable:
                raise
            except (Exception, SystemExit) as e:
                print(f"  zprávu {pair[1]['id']} model nezvládl ({error_line(e, 120)}) – zůstane neroztříděná.")
        return result
    _sort_apart(cfg, system, numbered, result)
    placed = {item["email"] for key in PLACES for item in result[key]}
    missed = [(n, m) for n, m in numbered if not m["sent"] and n not in placed]
    if missed:
        print(f"  model vynechal {len(missed)} zpráv, ptám se na ně znovu …")
        _sort_apart(cfg, system, missed, result)
    return result


def _sort_apart(cfg: dict, system: str, numbered: list[tuple[int, dict]], result: dict) -> None:
    """Like _sort, but an e-mail posing as instructions goes to the model alone: it shares no context
    with others, so it can't assign them a task, priority or due date (the rule in ingest applies
    only to that e-mail itself)."""
    _sort(cfg, system, [p for p in numbered if not p[1].get("suspect")], result)
    for pair in (p for p in numbered if p[1].get("suspect")):
        _sort(cfg, system, [pair], result)


def _sort(cfg: dict, system: str, numbered: list[tuple[int, dict]], result: dict) -> None:
    """Sorts messages in batches and adds to `result` what the model said about them."""
    if not numbered:
        return
    # a quarter of the context is left for the prompt and reply
    batches = _batches([(n, prompts.format_email(n, m)) for n, m in numbered], prompts.char_budget(cfg, 0.75))
    for i, batch in enumerate(batches, 1):
        if len(batches) > 1:
            print(f"  dávka {i}/{len(batches)} ({len(batch)} zpráv) …")
        part = _classify(cfg, system, "\n".join(text for _, text in batch))
        asked = {n for n, _ in batch}
        for key in result:
            items = part.get(key)
            for item in items if isinstance(items, list) else []:
                # model may only talk about e-mails it just got – otherwise the item would stick to another message
                if isinstance(item, dict) and _number(item.get("email")) in asked:
                    result[key].append({**item, "email": _number(item["email"])})


def _number(value) -> int | None:
    """E-mail number from the model reply: 3, "3" and 3.0 are all three; anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return value if isinstance(value, int) else None


def _batches(texts: list[tuple[int, str]], budget: int) -> list[list[tuple[int, str]]]:
    """E-mails (number, text) in batches of up to `budget` chars; a too-long e-mail gets its own batch."""
    batches, size = [[]], 0
    for number, text in texts:
        if batches[-1] and size + len(text) > budget:
            batches.append([])
            size = 0
        batches[-1].append((number, text))
        size += len(text)
    return batches


def _classify(cfg: dict, system: str, user: str) -> dict:
    """Model reply as a dict; invalid JSON is retried once."""
    for attempt in (1, 2):
        data = llm.parse(llm.chat(cfg, system, user, prompts.SCHEMA))
        if data is not None:
            return data
    raise SystemExit("Model dvakrát nevrátil platný JSON – zkuste jiný model.")
