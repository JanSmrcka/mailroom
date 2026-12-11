"""Roztřídění e-mailů modelem: dávky, které se vejdou do kontextu, kontrola odpovědi a spojení výsledků."""

from __future__ import annotations


from . import llm, prompts
from .text import error_line

# seznamy, z nichž v právě jednom má skončit každý přijatý e-mail
PLACES = ("action_items", "important", "fyi")


def summarize(messages: list[dict], cfg: dict, singly: bool = False) -> dict:
    """Výsledek má klíče podle prompts.SCHEMA; každá položka odkazuje na e-mail pořadím
    v `messages` (od 1) a ten odkaz je ověřený. Na přijaté zprávy, které model vynechal,
    se zeptá ještě jednou samostatně.

    `singly` = dávka už opakovaně selhala: každá zpráva jde modelu zvlášť a ta, na které to
    padá, zůstane neroztříděná (uložení ji zařadí mezi „přečtěte si“) – jeden e-mail tak
    nezastaví zpracování ostatních."""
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
    """Jako _sort, ale e-mail, který se tváří jako zadání, dostane model zvlášť: nesdílí kontext
    s jinými, takže jim nemůže přiřknout úkol, prioritu ani termín (pravidlo v ingest platí jen
    pro něj samotný)."""
    _sort(cfg, system, [p for p in numbered if not p[1].get("suspect")], result)
    for pair in (p for p in numbered if p[1].get("suspect")):
        _sort(cfg, system, [pair], result)


def _sort(cfg: dict, system: str, numbered: list[tuple[int, dict]], result: dict) -> None:
    """Roztřídí zprávy po dávkách a přidá do `result`, co na ně model řekl."""
    if not numbered:
        return
    # čtvrtina kontextu zůstává na zadání a odpověď
    batches = _batches([(n, prompts.format_email(n, m)) for n, m in numbered], prompts.char_budget(cfg, 0.75))
    for i, batch in enumerate(batches, 1):
        if len(batches) > 1:
            print(f"  dávka {i}/{len(batches)} ({len(batch)} zpráv) …")
        part = _classify(cfg, system, "\n".join(text for _, text in batch))
        asked = {n for n, _ in batch}
        for key in result:
            items = part.get(key)
            for item in items if isinstance(items, list) else []:
                # model smí mluvit jen o e-mailech, které právě dostal – jinak by se položka přilepila k cizí zprávě
                if isinstance(item, dict) and _number(item.get("email")) in asked:
                    result[key].append({**item, "email": _number(item["email"])})


def _number(value) -> int | None:
    """Číslo e-mailu z odpovědi modelu: 3, "3" i 3.0 jsou trojka; cokoli jiného nic."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return value if isinstance(value, int) else None


def _batches(texts: list[tuple[int, str]], budget: int) -> list[list[tuple[int, str]]]:
    """E-maily (číslo, text) po dávkách do `budget` znaků; příliš dlouhý e-mail má dávku sám."""
    batches, size = [[]], 0
    for number, text in texts:
        if batches[-1] and size + len(text) > budget:
            batches.append([])
            size = 0
        batches[-1].append((number, text))
        size += len(text)
    return batches


def _classify(cfg: dict, system: str, user: str) -> dict:
    """Odpověď modelu jako slovník; neplatný JSON se zkusí ještě jednou."""
    for attempt in (1, 2):
        data = llm.parse(llm.chat(cfg, system, user, prompts.SCHEMA))
        if data is not None:
            return data
    raise SystemExit("Model dvakrát nevrátil platný JSON – zkuste jiný model.")
