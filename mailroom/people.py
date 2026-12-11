"""Lidé: kdo je kdo mezi adresáty a koho míní jméno nebo oslovení v textu („Honzo“, „Jirko“).

Člověka určuje e-mailová adresa (tabulka people); jména slouží jen k tomu, aby se podle textu
našel správný adresát. Jméno je všude dvojice (zobrazované jméno, adresa).
"""

from __future__ import annotations

import re
import sqlite3

from .text import fold

Person = tuple  # (jméno, adresa)
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[\w.+-]+@[\w-]+")

# Domácké podoby → občanské jméno. Platí obecně, na konkrétní lidi se neváže.
NICKNAMES = {
    "honza": "jan", "honzik": "jan", "jenda": "jan", "jenik": "jan", "pepa": "josef", "pepik": "josef",
    "jozka": "josef", "kuba": "jakub", "kubik": "jakub", "vasek": "vaclav", "venca": "vaclav",
    "tonda": "antonin", "lada": "ladislav", "lojza": "alois", "bedra": "bedrich", "jirka": "jiri",
    "jura": "jiri", "kaja": "karel", "ondra": "ondrej", "mirek": "miroslav", "mira": "miroslav",
    "standa": "stanislav", "franta": "frantisek", "jarda": "jaroslav", "jara": "jaroslav",
    "vlada": "vladimir", "lubos": "lubomir", "zdenda": "zdenek", "slavek": "stanislav",
    "tom": "tomas", "tomik": "tomas", "dan": "daniel", "fanda": "frantisek", "mila": "miloslav",
    "vojta": "vojtech", "stepa": "stepan", "luky": "lukas", "domca": "dominik", "mata": "matej",
    "pavlik": "pavel", "martas": "martin", "kuba": "jakub", "fila": "filip", "zdenek": "zdenek",
    "lucka": "lucie", "luci": "lucie", "peta": "petr", 
    "katka": "katerina", "kacka": "katerina", "kaca": "katerina", "evca": "eva", "evka": "eva",
    "hanka": "hana", "janka": "jana", "verca": "veronika", "verka": "vera", "martinka": "martina",
    "petka": "petra", "terka": "tereza", "bara": "barbora", "barca": "barbora",
    "zuzka": "zuzana", "marketka": "marketa", "maruska": "marie", "majka": "marie", "anicka": "anna",
    "bob": "robert", "rob": "robert", "bill": "william", "will": "william", "dick": "richard",
    "rick": "richard", "mike": "michael", "tony": "anthony", "dave": "david", "steve": "steven",
    "chris": "christopher", "alex": "alexander", "andy": "andrew", "jim": "james", "joe": "joseph",
    "kate": "katherine", "liz": "elizabeth", "sam": "samuel", "ben": "benjamin", "nick": "nicholas",
}
# Slova, která ke jménu nepatří: tituly a značky externistů
NOT_A_NAME = {"ing", "mgr", "bc", "dr", "phd", "ph", "csc", "mba", "judr", "mudr", "rndr", "phdr", "paeddr",
              "doc", "prof", "dis", "arch", "mr", "mrs", "ms", "ext", "external", "extern"}


# ---- jména ------------------------------------------------------------------

def name_words(text: str) -> list[str]:
    """Slova jména bez diakritiky, titulů a poznámek v závorce: 'Ing. Novák, Jan (ACME)' → novak, jan."""
    words = re.findall(r"[^\W\d_]+", fold(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text or "")))
    return [w for w in words if len(w) > 1 and w not in NOT_A_NAME]


def _forms(word: str) -> set[str]:
    """V jakých podobách může být totéž jméno: jak je napsané, v 1. pádě a občanským jménem.
    'honzo' → honzo, honza, jan; 'petre' → petre, petr; 'mirku' → mirku, mirek, miroslav."""
    forms = {word}
    if word.endswith("o"):
        forms.add(word[:-1] + "a")               # Honzo → Honza, Martino → Martina
    if word.endswith(("e", "i", "u")):
        forms.add(word[:-1])                     # Martine → Martin, Tomáši → Tomáš, Davidu → David
    if word.endswith("ku"):
        forms.add(word[:-2] + "ek")              # Mirku → Mirek, Vašku → Vašek
    if word.endswith("le"):
        forms.add(word[:-2] + "el")              # Pavle → Pavel, Karle → Karel
    return forms | {NICKNAMES[f] for f in forms if f in NICKNAMES}


def _person_words(person: Person) -> set[str]:
    """Všechna slova, kterými lze člověka nazvat (jméno, příjmení, občanská podoba přezdívky)."""
    name, address = person
    words = name_words(name) or name_words(address.split("@")[0].replace(".", " "))
    return set(words) | {NICKNAMES[w] for w in words if w in NICKNAMES}


def _called(who: list[str], person: Person) -> bool:
    """Sedí na člověka každé slovo z `who` (v některé své podobě)?"""
    words = _person_words(person)
    return bool(who) and all(_forms(w) & words for w in who)


def same_person(a: str, b: str) -> bool:
    """Jsou dvě jména týž člověk? Bez adresy to jde říct jen při shodě jména i příjmení:
    'Ext Jan Sokol' ~ 'Sokol, Jan', ale 'Petr Fiala' není 'Petr Wagner'."""
    first, second = set(name_words(a)), set(name_words(b))
    shorter, longer = sorted((first, second), key=len)
    return len(shorter) >= 2 and shorter <= longer


def resolve(who: str, tiers: list[list[Person]]) -> Person | None:
    """Jméno, oslovení nebo adresa z textu ('Honzo', 'Jan Novák', 'jan@x') → konkrétní člověk.

    `tiers` = skupiny lidí podle přednosti: přímí adresáti, kopie, ostatní účastníci vlákna.
    Vrací člověka z první skupiny, kde sedí právě jeden; (who, "") když jich tam sedí víc a nejde
    rozhodnout; None, když nesedí nikdo nikde (tým, systém, někdo mimo vlákno). Nehádá se:
    zdrobnělina, kterou slovník nezná, raději nenajde nikoho než cizího člověka."""
    address = ADDRESS.search(who or "")
    if address:
        hit = next((p for people in tiers for p in people if p[1] == address[0].lower()), None)
        if hit:
            return hit
    words = name_words(ADDRESS.sub(" ", who or "")) or name_words(address[0].split("@")[0].replace(".", " ") if address else "")
    for people in tiers:
        hits = [p for p in dict.fromkeys(people) if _called(words, p)]
        if hits:
            return hits[0] if len(hits) == 1 else (who, "")
    return None


# ---- lidé v databázi --------------------------------------------------------

def remember(db: sqlite3.Connection, person: Person, me: bool = False) -> int | None:
    """Založí člověka podle adresy (nebo doplní jméno) a vrátí jeho ID. Volající drží transakci."""
    name, address = person
    if "@" not in address:
        return None
    db.execute("INSERT INTO people (address, name, me) VALUES (?, ?, ?) ON CONFLICT(address) DO UPDATE SET "
               "name = COALESCE(NULLIF(excluded.name, ''), name), me = max(me, excluded.me)",
               (address.lower(), name.strip(), int(me)))
    return db.execute("SELECT id FROM people WHERE address = ?", (address.lower(),)).fetchone()[0]


def link_message(db: sqlite3.Connection, m: dict) -> None:
    """Zapíše, kdo zprávu psal a komu šla (From/To/Cc). Odesílatel odeslané zprávy je čtenář."""
    for role, people in (m.get("people") or {}).items():
        for person in people:
            person_id = remember(db, person, me=m["sent"] and role == "from")
            if person_id:
                db.execute("INSERT OR IGNORE INTO message_people VALUES (?, ?, ?)", (m["id"], person_id, role))


def my_addresses(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT address FROM people WHERE me = 1")}
