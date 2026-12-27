"""In-memory, account-local snapshots. No I/O or dependency on a provider SDK."""
import re
import secrets
import unicodedata
try:
    import sqlite3
except ImportError:
    sqlite3 = None

_SORT = {"title":"name,writer", "author":"(writer=''),surname,writer,name",
         "series":"(collection=''),series_key,collection,volume,name",
         "continue":"recent DESC,name,writer"}


def _display(value, fallback=""):
    if type(value) is not str or len(value) > 512:
        return fallback
    text = unicodedata.normalize("NFKC", value)
    if any(unicodedata.category(c).startswith("C") for c in text):
        return fallback
    if re.search(r"(?<![0-9])/|/(?![0-9])|[\\<>@]|\b(?:www\.|[a-z][a-z0-9+.-]*:\S)", text, re.I):
        return fallback
    return " ".join(text.split())[:180] or fallback


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if not unicodedata.combining(c))


def _seconds(value, maximum=100_000_000):
    return int(value) if type(value) in (int, float) and 0 <= value < maximum else 0


def _surname(author):
    primary = re.split(r", | & | and ", author, maxsplit=1)[0].split()
    if len(primary)>1 and primary[-1].rstrip(".") in ("jr","sr","ii","iii","iv"):
        primary.pop()
    return primary[-1] if primary else ""


def _series_key(name):
    return re.sub(r"^(?:the|an|a) ", "", name)


class Catalog:
    """Create one snapshot per account and library refresh, never per page."""

    def __init__(self, downloads, *, metadata=None, progress=None):
        metadata = metadata or {}
        progress = progress or {}
        self._offline = {}
        self._rows = []
        self._extra = {}
        self._details = {}
        for key in dict.fromkeys((*downloads, *metadata)):
            if type(key) is not str or not key:
                continue
            local = key.startswith("local:")
            entry = downloads.get(key)
            if local and entry is None:
                continue
            info = {} if local else metadata.get(key, {})
            if not isinstance(info, dict) or (not local and key in metadata
                                              and info.get("status") != "Active"):
                continue
            title = _display(info.get("title"), _display(entry[0]) if entry else "") or "Untitled"
            author = _display(info.get("author"))
            duration = _seconds(info.get("duration"))
            mark = progress.get(key, {})
            mark = mark if isinstance(mark, dict) else {}
            position = _seconds(mark.get("seconds"))
            finished = mark.get("finished") is True or bool(duration and position == duration)
            if duration and position >= duration:
                position = 0
            # Compare bookmark times, even for completed books or rewinds to zero.
            # Some imported library entries only have a listening date, with no file.
            stamp = mark.get("updated",info.get("listened"))
            recent = stamp if type(stamp) in (float,int) and 0 < stamp < 10**11 else 0
            handle = secrets.token_hex(16)
            if entry is not None:
                self._offline[handle] = (key, entry)
            row = dict(id=handle, title=title, author=author, offline=entry is not None,
                       resume=position, duration=duration or None)
            series = _display(info.get("series"))
            number = info.get("number")
            if type(number) is not str or not re.fullmatch(r"\d{1,6}(?:\.\d{1,4})?",number):
                number = ""
            self._extra[handle] = dict(series=series,number=number,recent=recent,finished=finished,
                                       surname=_surname(_fold(author)))
            self._details[handle]=(key,title,author)
            self._rows.append((row, _fold(title), _fold(author), recent))

        self._db = None
        if sqlite3 is not None:
            # Build once off the event loop. The plugin's library lock serializes
            # queries after handoff. Keep the database and sort files in RAM.
            try:
                db = sqlite3.connect(":memory:", check_same_thread=False)
                try:
                    db.execute("PRAGMA temp_store=MEMORY")
                    db.execute("""CREATE TABLE books (
                        handle TEXT PRIMARY KEY, title TEXT, author TEXT, offline INTEGER,
                        resume INTEGER, duration INTEGER, name TEXT, writer TEXT, recent REAL,
                        surname TEXT, collection TEXT, series_key TEXT, volume REAL)""")
                    db.executemany("INSERT INTO books VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                        (r["id"],r["title"],r["author"],int(r["offline"]),r["resume"],
                         r["duration"],name,writer,recent,extra["surname"],collection,
                         _series_key(collection),float(extra["number"] or "inf"))
                        for r,name,writer,recent in self._rows
                        for extra in [self._extra[r["id"]]] for collection in [_fold(extra["series"])]))
                    for key, order in _SORT.items():
                        db.execute(f"CREATE INDEX by_{key} ON books ({order})")
                    db.commit()
                    db.execute("PRAGMA query_only=ON")
                except Exception:
                    db.close()
                    raise
                self._db = db
                self._rows.clear()
            except sqlite3.Error:
                pass  # A minimal Decky Python runtime can still use the list.

    def close(self):
        db = getattr(self, "_db", None)
        if db is not None:
            self._db = None
            db.close()

    def __del__(self):
        self.close()

    def _query(self, words, sort, offline_only, offset, limit):
        predicates = ["offline=1"] if offline_only else ["1"]
        args = []
        for word in words:
            predicates.append("(instr(name,?) OR instr(writer,?) OR instr(collection,?))")
            args.extend((word,word,word))
        where = " AND ".join(predicates)
        total = self._db.execute("SELECT count(*) FROM books WHERE "+where,args).fetchone()[0]
        sql = ("SELECT handle,title,author,offline,resume,duration FROM books WHERE "
               +where+" ORDER BY "+_SORT[sort]+" LIMIT ? OFFSET ?")
        rows = self._db.execute(sql,(*args,limit,offset))
        items = [dict(id=h,title=t,author=a,offline=bool(o),resume=r,duration=d,**self._extra[h])
                 for h,t,a,o,r,d in rows]
        return dict(items=items,total=total,nextOffset=offset+limit if offset+limit < total else None)

    def key_for(self,handle):
        if type(handle) is str and handle in self._details:
            return self._details[handle][0]
        return None

    def display_for(self,handle):
        return self._details[handle][1:]

    def page(self, *, query="", sort="continue", offline_only=False, offset=0, limit=12):
        if (type(query) is not str or len(query) > 128 or type(offline_only) is not bool
                or type(offset) is not int or not 0 <= offset <= 2**31
                or type(limit) is not int or not 1 <= limit <= 40
                or sort not in ("continue", "title", "author", "series")):
            raise ValueError("Invalid library options")
        words = _fold(query).split()
        if self._db is not None:
            return self._query(words,sort,offline_only,offset,limit)
        rows = [r for r in self._rows if (not offline_only or r[0]["offline"])
                and all(word in r[1] or word in r[2] or word in _fold(self._extra[r[0]["id"]]["series"]) for word in words)]

        def order(r):
            _, title, author, recent = r
            extra = self._extra[r[0]["id"]]
            if sort == "series":
                series = _fold(extra["series"])
                return not series, _series_key(series), series, float(extra["number"] or "inf"), title
            if sort == "author":
                return not author, extra["surname"], author, title
            if sort == "title":
                return title, author
            return -recent, title, author

        rows.sort(key=order)
        end = offset + limit
        return dict(items=[dict(r[0],**self._extra[r[0]["id"]]) for r in rows[offset:end]], total=len(rows),
                    nextOffset=end if end < len(rows) else None)

    def resolve(self, handle, fresh_downloads):
        """Backend only. Return the original (title, path) after revalidation."""
        if type(handle) is str and handle in self._offline:
            key, entry = self._offline[handle]
            if fresh_downloads.get(key) == entry:
                return entry
        return None
