"""Bounded MP4 chapter metadata reader. No seeks, audio decoding or path lookups."""
import os
import re
import stat
import unicodedata

_MAX = 2048


def _check(ok):
    if not ok:
        raise ValueError("unsupported chapter metadata")


def _uint(data):
    return int.from_bytes(data, "big")


def _title(data, index):
    encoding = "utf-16" if data.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8-sig"
    text = unicodedata.normalize("NFKC", data.decode(encoding, "replace"))
    text = "".join(" " if unicodedata.category(c).startswith("C") else c for c in text)
    text = " ".join(text.split())
    if not text or re.search(r"[/\\<>@]|\b(?:www\.|[a-z][a-z0-9+.-]*:\S)", text, re.I):
        return f"Chapter {index+1}"
    return text[:180]


def _add(rows, start, text):
    _check(0 <= start < 10**11 and (not rows or start > rows[-1][0]))
    rows.append((start, _title(text, len(rows))))


class _Reader:
    def __init__(self, fd):
        self.fd = fd
        info = os.fstat(fd)
        _check(stat.S_ISREG(info.st_mode))
        self.file = (0, info.st_size)
        self.calls = 8192
        self.remaining = 2 * 1024 * 1024

    def read(self, box, offset, size):
        self.calls -= 1
        self.remaining -= size
        _check(self.calls >= 0 and self.remaining >= 0)
        start, end = box
        _check(0 <= offset and 0 <= size <= end - start - offset)
        data = os.pread(self.fd, size, start + offset)
        _check(len(data) == size)
        return data

    def children(self, box):
        pos, end = box
        while pos < end:
            header = self.read((pos, end), 0, 8)
            size = _uint(header[:4]) or end - pos
            width = 8
            if size == 1:
                size = _uint(self.read((pos, end), 8, 8))
                width = 16
            _check(width <= size <= end - pos)
            yield header[4:], (pos + width, pos + size)
            pos += size

    def nero(self, box):
        version = self.read(box, 0, 1)[0]
        _check(version in (0, 1))
        pos = 4 + version * 4
        count = self.read(box, pos, 1)[0]
        pos += 1
        rows = []
        for _ in range(count):
            header = self.read(box, pos, 9)
            length = header[8]
            _add(rows, _uint(header[:8]) // 10000, self.read(box, pos + 9, length))
            pos += 9 + length
        return rows

    def table(self, box, width, offset=4):
        count = _uint(self.read(box, offset, 4))
        _check(0 < count <= _MAX)
        data = self.read(box, offset + 4, width * count)
        return [data[i:i+width] for i in range(0, len(data), width)]

    def timed_text(self, track, media):
        # Only the identity edit is supported. Other edits shift the timeline.
        if b"edts" in track:
            edit = dict(self.children(track[b"edts"]))[b"elst"]
            version = self.read(edit, 0, 1)[0]
            _check(version in (0, 1))
            w = 4 + version * 4
            _check(_uint(self.read(edit, 4, 4)) == 1)
            _check(_uint(self.read(edit, 8+w, w+4)) == 65536)
        mdia = dict(self.children(track[b"mdia"]))
        header = mdia[b"mdhd"]
        version = self.read(header, 0, 1)[0]
        _check(version in (0, 1))
        scale = _uint(self.read(header, 12 + 8*version, 4))
        _check(scale > 0)
        stbl = dict(self.children(mdia[b"minf"]))[b"stbl"]
        boxes = dict(self.children(stbl))
        _check(self.read(boxes[b"stsd"], 12, 4) in (b"text", b"tx3g"))
        _check(b"ctts" not in boxes)
        sizes = boxes[b"stsz"]
        fixed = _uint(self.read(sizes, 4, 4))
        count = _uint(self.read(sizes, 8, 4))
        _check(0 < count <= _MAX)
        lengths = [fixed]*count if fixed else [_uint(x) for x in self.table(sizes, 4, 8)]
        starts = []
        ticks = 0
        for entry in self.table(boxes[b"stts"], 8):
            n, delta = _uint(entry[:4]), _uint(entry[4:])
            _check(0 < n <= count - len(starts))
            for _ in range(n):
                starts.append(ticks * 1000 // scale)
                ticks += delta
        _check(len(starts) == count)
        chunks = self.table(boxes[b"co64"], 8) if b"co64" in boxes else self.table(boxes[b"stco"], 4)
        runs = {}
        for entry in self.table(boxes[b"stsc"], 12):
            first, n = _uint(entry[:4]), _uint(entry[4:8])
            _check(1 <= first <= len(chunks) and first not in runs and _uint(entry[8:]) == 1)
            runs[first] = n
        rows = []
        n = 0
        for i, chunk in enumerate(chunks, 1):
            n = runs.get(i, n)
            _check(0 < n <= count - len(rows))
            pos = _uint(chunk)
            for _ in range(n):
                index = len(rows)
                end = pos + lengths[index]
                _check(any(a <= pos < end <= b for a, b in media))
                length = _uint(self.read((pos, end), 0, 2))
                _check(length <= 2048)
                _add(rows, starts[index], self.read((pos, end), 2, length))
                pos = end
        _check(len(rows) == count)
        return rows

    def chapters(self):
        top = list(self.children(self.file))
        media = [box for kind,box in top if kind == b"mdat"]
        _check(len(media) <= 128)
        movie = list(self.children(dict(top)[b"moov"]))
        refs, tracks = [], {}
        nero = []
        for kind, box in movie:
            try:
                if kind == b"udta":
                    nero = self.nero(dict(self.children(box))[b"chpl"])
                if kind != b"trak":
                    continue
                track = dict(self.children(box))
                if b"tref" in track:
                    chap = dict(self.children(track[b"tref"])).get(b"chap")
                    if chap:
                        data = self.read(chap, 0, min(64, chap[1]-chap[0]))
                        refs.extend(_uint(data[i:i+4]) for i in range(0, len(data)-3, 4))
                tk = track[b"tkhd"]
                version = self.read(tk, 0, 1)[0]
                _check(version in (0,1))
                tracks[_uint(self.read(tk, 12 + version*8, 4))] = track
            except (ValueError, KeyError):
                continue
        # chpl uses an 8-bit count. A referenced text track may contain more.
        for ref in dict.fromkeys(refs):
            if ref in tracks:
                try:
                    rows = self.timed_text(tracks[ref], media)
                    if len(rows) >= len(nero):
                        return rows
                except (ValueError, KeyError):
                    continue
        return nero


def embedded_chapters(fd):
    """Return ordered (start_ms, title) pairs, or [] for unreadable/unsupported input."""
    try:
        return _Reader(fd).chapters()
    except (ValueError, KeyError, OSError, OverflowError, TypeError):
        return []
