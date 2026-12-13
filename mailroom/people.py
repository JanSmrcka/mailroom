"""People: who is who among recipients, and whom a name or greeting in the text means („Honzo“, „Jirko“).

A person is identified by e-mail address (table people); names only serve to find the right
recipient from the text. A name is everywhere a pair (display name, address).
"""

from __future__ import annotations

import re
import sqlite3

from .text import fold

Person = tuple  # (name, address)
ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|[\w.+-]+@[\w-]+")

# Nicknames → formal first name. General, not tied to specific people.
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
# Words that are not part of a name: titles and contractor markers
NOT_A_NAME = {"ing", "mgr", "bc", "dr", "phd", "ph", "csc", "mba", "judr", "mudr", "rndr", "phdr", "paeddr",
              "doc", "prof", "dis", "arch", "mr", "mrs", "ms", "ext", "external", "extern"}


# ---- names -------------------------------------------------------------------

def name_words(text: str) -> list[str]:
    """Name words without diacritics, titles and bracketed notes: 'Ing. Novák, Jan (ACME)' → novak, jan."""
    words = re.findall(r"[^\W\d_]+", fold(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text or "")))
    return [w for w in words if len(w) > 1 and w not in NOT_A_NAME]


def _forms(word: str) -> set[str]:
    """Forms the same name can take: as written, in the nominative, and as the formal name.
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
    """All words a person can be called by (first name, surname, formal form of a nickname)."""
    name, address = person
    words = name_words(name) or name_words(address.split("@")[0].replace(".", " "))
    return set(words) | {NICKNAMES[w] for w in words if w in NICKNAMES}


def _called(who: list[str], person: Person) -> bool:
    """Does every word of `who` (in one of its forms) match the person?"""
    words = _person_words(person)
    return bool(who) and all(_forms(w) & words for w in who)


def same_person(a: str, b: str) -> bool:
    """Are two names the same person? Without an address only when first name and surname both match:
    'Ext Jan Sokol' ~ 'Sokol, Jan', but 'Petr Fiala' is not 'Petr Wagner'."""
    first, second = set(name_words(a)), set(name_words(b))
    shorter, longer = sorted((first, second), key=len)
    return len(shorter) >= 2 and shorter <= longer


def resolve(who: str, tiers: list[list[Person]]) -> Person | None:
    """Name, greeting or address from the text ('Honzo', 'Jan Novák', 'jan@x') → a specific person.

    `tiers` = groups of people by precedence: direct recipients, Cc, other thread participants.
    Returns the person from the first group where exactly one matches; (who, "") when several match
    there and it can't be decided; None when nobody matches anywhere (team, system, someone outside
    the thread). No guessing: a diminutive the table doesn't know finds nobody rather than a stranger."""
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


# ---- people in the database -------------------------------------------------

def remember(db: sqlite3.Connection, person: Person, me: bool = False) -> int | None:
    """Creates a person by address (or fills in the name) and returns their ID. Caller holds the transaction."""
    name, address = person
    if "@" not in address:
        return None
    db.execute("INSERT INTO people (address, name, me) VALUES (?, ?, ?) ON CONFLICT(address) DO UPDATE SET "
               "name = COALESCE(NULLIF(excluded.name, ''), name), me = max(me, excluded.me)",
               (address.lower(), name.strip(), int(me)))
    return db.execute("SELECT id FROM people WHERE address = ?", (address.lower(),)).fetchone()[0]


def link_message(db: sqlite3.Connection, m: dict) -> None:
    """Records who wrote the message and to whom it went (From/To/Cc). The sender of a sent message is the reader."""
    for role, people in (m.get("people") or {}).items():
        for person in people:
            person_id = remember(db, person, me=m["sent"] and role == "from")
            if person_id:
                db.execute("INSERT OR IGNORE INTO message_people VALUES (?, ?, ?)", (m["id"], person_id, role))


def my_addresses(db: sqlite3.Connection) -> set[str]:
    return {r[0] for r in db.execute("SELECT address FROM people WHERE me = 1")}
