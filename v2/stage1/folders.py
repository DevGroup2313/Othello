"""Folders for headlines.

Every headline has one home. A new one goes by itself into the folder of its day, and the days stand in their months:
the day it was published, or, when its source gives no usable date, the day it was collected (`day_is` says which).
A person can make folders of their own and move headlines into them; a headline that was moved stays where it was put.
An event's headlines are shown together too, and keep their home. No folder action ever deletes a headline.

Nothing here reads the whole list: a page holds 100 headlines, and the next one begins after the last headline shown."""

from __future__ import annotations

import re

from .store import Store, fold, now

PAGE = 100
NAME = 80


class Folders:
    def __init__(self, db: Store, record, titled=lambda e: e):
        self.db, self.record, self.titled = db, record, titled

    # -------------------------------------------------- what there is

    def tree(self) -> dict:
        own = self.db.all("SELECT f.id, f.name, (SELECT COUNT(*) FROM articles a WHERE a.folder_id = f.id) AS n FROM folders f ORDER BY f.name COLLATE NOCASE")
        months: dict[str, dict] = {}
        for r in self.db.all("SELECT day, COUNT(*) AS n FROM articles WHERE folder_id IS NULL GROUP BY day ORDER BY day DESC"):
            m = months.setdefault(r["day"][:7], {"month": r["day"][:7], "n": 0, "days": []})
            m["n"] += r["n"]
            m["days"].append(r)
        events = self.db.all("SELECT e.id, e.title, COUNT(*) AS n FROM events e JOIN event_articles ea ON ea.event_id = e.id GROUP BY e.id ORDER BY e.id DESC")
        return {"all": self.db.one("SELECT COUNT(*) AS n FROM articles")["n"], "own": own, "months": list(months.values()),
                "events": [{"id": e["id"], "title": self.titled(e)["title"], "n": e["n"]} for e in events],
                "outlets": self.db.all("SELECT id, domain, name FROM outlets o WHERE EXISTS (SELECT 1 FROM articles WHERE outlet_id = o.id) "
                                       "ORDER BY COALESCE(name, domain) COLLATE NOCASE"),
                "countries": [r["country"] for r in self.db.all("SELECT DISTINCT country FROM outlets o WHERE country IS NOT NULL AND EXISTS "
                                                                "(SELECT 1 FROM articles WHERE outlet_id = o.id) ORDER BY country")],
                "languages": [r["language"] for r in self.db.all("SELECT DISTINCT language FROM headlines ORDER BY language")]}

    @staticmethod
    def _place(place: str) -> tuple[str, list]:
        """The headlines of one folder: "all", "own:3", "day:2026-12-26", "month:2026-12" or "event:5"."""
        kind, _, key = str(place or "all").partition(":")
        if kind == "all" and not key:
            return "1", []
        if kind == "own" and key.isdigit():
            return "a.folder_id = ?", [int(key)]
        if kind == "event" and key.isdigit():
            return "a.id IN (SELECT article_id FROM event_articles WHERE event_id = ?)", [int(key)]
        if kind == "day" and re.fullmatch(r"\d{4}-\d\d-\d\d", key):
            return "a.folder_id IS NULL AND a.day = ?", [key]
        if kind == "month" and re.fullmatch(r"\d{4}-\d\d", key):
            return "a.folder_id IS NULL AND a.day BETWEEN ? AND ?", [key + "-01", key + "-31"]
        raise ValueError("There is no such folder.")

    def page(self, want: dict) -> dict:
        """One page of headlines, newest first. `after` is the last one of the page before it."""
        where, args = self._place(want.get("folder"))
        where = [where]

        def also(sql, *values):
            where.append(sql)
            args.extend(values)
        for word in fold(str(want.get("words") or ""))[:300].split()[:12]:      # every word must be in the headline or in its English
            also("(instr(a.find, ?) > 0 OR a.headline IN (SELECT text FROM headlines WHERE instr(find, ?) > 0))", word, word)
        if want.get("outlet"):
            also("a.outlet_id = ?", int(want["outlet"]))
        if want.get("country"):
            also("a.outlet_id IN (SELECT id FROM outlets WHERE country IS ?)", None if want["country"] == "unknown" else str(want["country"]))
        if want.get("language") == "unchecked":
            also("NOT EXISTS (SELECT 1 FROM headlines h WHERE h.text = a.headline)")
        elif want.get("language"):
            also("a.headline IN (SELECT text FROM headlines WHERE language = ?)", str(want["language"]))
        for key, sign in (("from", ">="), ("to", "<=")):
            if want.get(key):
                if not re.fullmatch(r"\d{4}-\d\d-\d\d", str(want[key])):
                    raise ValueError("Give a date as year, month and day.")
                also(f"a.day {sign} ?", want[key])
        if want.get("event") in ("any", "none"):
            also(("" if want["event"] == "any" else "NOT ") + "EXISTS (SELECT 1 FROM event_articles ea WHERE ea.article_id = a.id)")
        total = None
        if want.get("after"):
            at, _, last = str(want["after"]).rpartition("|")
            if not last.isdigit():
                raise ValueError("That page is not known.")
            also("(a.sort_at, a.id) < (?, ?)", at, int(last))
        else:
            total = self.db.one(f"SELECT COUNT(*) AS n FROM articles a WHERE {' AND '.join(where)}", tuple(args))["n"]
        rows = self.db.all("SELECT a.id, a.url, a.headline, a.published_at, a.time_is, a.origin, a.day, a.day_is, a.sort_at, a.folder_id, f.name AS folder, "
                           "o.domain AS outlet, o.name AS outlet_name, (SELECT MIN(event_id) FROM event_articles WHERE article_id = a.id) AS event_id "
                           "FROM articles a JOIN outlets o ON o.id = a.outlet_id LEFT JOIN folders f ON f.id = a.folder_id "
                           f"WHERE {' AND '.join(where)} ORDER BY a.sort_at DESC, a.id DESC LIMIT ?", (*args, PAGE + 1))
        more, rows = len(rows) > PAGE, rows[:PAGE]
        titles = {}
        for r in rows:
            e = r["event_id"]
            if e and e not in titles:
                titles[e] = self.titled(self.db.one("SELECT * FROM events WHERE id = ?", (e,)))["title"]
            r["event_title"] = titles.get(e)
        return {"articles": self.db.dress(rows), "total": total, "size": PAGE, "next": f"{rows[-1]['sort_at']}|{rows[-1]['id']}" if more else None}

    # -------------------------------------------------- what a person does with folders; each is written in the record

    def _name(self, name, but: int | None = None) -> str:
        name = " ".join(str(name or "").split())
        if not name:
            raise ValueError("Give the folder a name.")
        if len(name) > NAME:
            raise ValueError(f"A folder's name has at most {NAME} characters.")
        if any(fold(f["name"]) == fold(name) and f["id"] != but for f in self.db.all("SELECT id, name FROM folders")):
            raise ValueError(f"There is already a folder named “{name}”.")
        return name

    def _own(self, folder) -> dict:
        f = self.db.one("SELECT * FROM folders WHERE id = ?", (int(folder or 0),))
        if not f:
            raise ValueError("That folder is not there any more.")
        return f

    def create(self, name, by: str, **more) -> dict:
        name = self._name(name)
        fid = self.db.run("INSERT INTO folders (name, made_at, made_by) VALUES (?, ?, ?)", (name, now(), by))
        self.record.add("folder_created", by, folder=name, id=fid, **more)
        return {"id": fid, "name": name}

    def rename(self, folder, name, by: str, **more) -> dict:
        f = self._own(folder)
        name = self._name(name, f["id"])
        if name != f["name"]:
            self.db.run("UPDATE folders SET name = ? WHERE id = ?", (name, f["id"]))
            self.record.add("folder_renamed", by, id=f["id"], was=f["name"], folder=name, **more)
        return {"id": f["id"], "name": name}

    def delete(self, folder, by: str) -> dict:
        """The folder goes; its headlines go back to the folders of their days."""
        f = self._own(folder)
        with self.db.conn() as c:                # both or neither
            back = c.execute("UPDATE articles SET folder_id = NULL WHERE folder_id = ?", (f["id"],)).rowcount
            c.execute("DELETE FROM folders WHERE id = ?", (f["id"],))
        self.record.add("folder_deleted", by, folder=f["name"], id=f["id"], headlines_back_to_date_folders=back)
        return {"back": back}

    def merge(self, place: str, into, by: str) -> dict:
        """Every headline of one folder moves into a person's own folder. A person's folder that was emptied so is gone;
        a day's or a month's folder shows again only when it has new headlines."""
        kind, _, key = str(place or "").partition(":")
        if kind not in ("own", "day", "month"):
            raise ValueError("Choose one of your folders, a day or a month. An event's headlines stay together by themselves.")
        to, where, args = self._own(into), *self._place(place)
        source = self._own(key)["name"] if kind == "own" else key
        if kind == "own" and int(key) == to["id"]:
            raise ValueError("Choose another folder to merge it into.")
        with self.db.conn() as c:
            moved = c.execute(f"UPDATE articles AS a SET folder_id = ? WHERE {where}", (to["id"], *args)).rowcount
            if kind == "own":
                c.execute("DELETE FROM folders WHERE id = ?", (int(key),))
        self.record.add("folders_merged", by, merged=source, into=to["name"], id=to["id"], headlines=moved)
        return {"moved": moved, "into": to["name"]}

    def move(self, ids, into, by: str) -> dict:
        """`into`: one of the person's folders, or None for the folders of the headlines' own days."""
        ids = sorted({int(i) for i in ids or []})
        if not ids:
            raise ValueError("Select at least one headline first.")
        if len(ids) > 500:
            raise ValueError("At most 500 headlines can be moved at once. To move a whole folder, merge it into another.")
        to = self._own(into) if into else None
        marks = ",".join("?" * len(ids))
        came = self.db.all(f"SELECT COALESCE(f.name, a.day) AS place, COUNT(*) AS n FROM articles a LEFT JOIN folders f ON f.id = a.folder_id "
                           f"WHERE a.id IN ({marks}) AND a.folder_id IS NOT ? GROUP BY a.folder_id, place", (*ids, to["id"] if to else None))
        if not came:
            return {"moved": 0}
        with self.db.conn() as c:
            moved = c.execute(f"UPDATE articles SET folder_id = ? WHERE id IN ({marks}) AND folder_id IS NOT ?",
                              (to["id"] if to else None, *ids, to["id"] if to else None)).rowcount
        self.record.add("headlines_moved", by, into=to["name"] if to else "their date folders", headlines=moved, came_from={r["place"]: r["n"] for r in came}, ids=ids)
        return {"moved": moved}

    # -------------------------------------------------- "Draft with AI" for a folder's name

    def field_name(self, body: dict) -> dict:
        ids = [int(i) for i in body.get("ids") or []][:20]
        if ids:
            rows = self.db.all(f"SELECT headline FROM articles WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))
        else:
            rows = self.db.all("SELECT headline FROM articles WHERE folder_id = ? ORDER BY sort_at DESC LIMIT 20", (int(body.get("folder") or 0),))
        if not rows:
            raise ValueError("Select some headlines first: the name is drafted from them.")
        self.db.dress(rows)
        return {"box": "A folder's name", "one_line": True, "max_tokens": 30, "known": "Headlines in the folder:\n" + "\n".join("- " + (r["headline_en"] or r["headline"])[:200] for r in rows),
                "ask": "A short name, two to five words, for a folder that holds these headlines."}
