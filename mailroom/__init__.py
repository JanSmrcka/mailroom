"""Shrnutí pošty z Apple Mail lokálním modelem (Ollama) → SQLite → Obsidian.

Bez závislostí, Python 3.9+. Text pošty jde po síti jen modelu na `ollama_url` (viz SECURITY.md). Zdroj pravdy je ~/.config/mailroom/mail.db;
poznámky v Obsidianu i stav pro Raycast se z ní generují.

Kudy teče běh (pipeline.run):

    intake            které zprávy jsou nové (podle Message-ID) a mají jít modelu
    mailbox, emlx     čtení Mailu (index + .emlx soubory, přílohy, pozvánky)
    folders           které složky se čtou
    rules             pravidla jedním klikem označí zprávy (ztlumené vlákno, odesílatel)
    prompts, llm      co se říká modelu a jak se s ním mluví
    summarize         roztřídění e-mailů modelem po dávkách, kontrola jeho odpovědi
    ingest            uložení výsledku do databáze (úkoly, poznámky, čekání, pozvánky)
    tracking          co se děje samo: značka po odpovědi, sundaná vlaječka, proběhlá schůzka
    waiting           čekání na odpověď: model posoudí, jestli ten člověk opravdu odpověděl
    notes             poznámky v Obsidianu z databáze a zaškrtnutí zpět
    notifications     upozornění a ranní souhrn
    meetings          schůzky z Kalendáře a co visí s účastníky
    store             schéma, migrace, úklid a záloha databáze

Kolem toho:

    cli               příkazová řádka (vstup: mailroom.py)
    ui                stav a příkazy pro Raycast
    drafts, jobs      koncepty odpovědí, shrnutí vlákna na vyžádání (fronta úloh pro agenta)
    directory         pohled po lidech: co mám s kým
    feedback          zpětná vazba z kliknutí: přesnost úkolů, vzorky pro měření, návrhy pravidel
    review            týdenní přehled do poznámek
    agent, services   launchd agent, ovládání Ollamy, zdraví provozu
    config, text      konfigurace a cesty, práce s textem
    people            lidé (člověk = adresa), jména a oslovení

Agent běží každou minutu: dokud se v Mailu nic nezmění, dělá jen to, co řídí čas (pipeline.tick).

Zprávy se mezi moduly předávají jako slovníky (klíče viz mailbox.fetch_messages). Chyba určená
uživateli je SystemExit s českou zprávou; cli ji uloží a ukáže v UI.
"""
