import os
import tempfile
import unittest
from unittest.mock import patch

from py_modules.bookside_embedded import embedded_chapters


def num(n, width=4):
    return n.to_bytes(width, "big")


def atom(kind, data):
    return num(len(data)+8)+kind+data


def nero(version=1, entries=((0,b"Intro"),(1456,b"Two"))):
    body = bytes([version])+bytes(3+4*version)+bytes([len(entries)])
    for ms, title in entries:
        body += num(ms*10000,8)+bytes([len(title)])+title
    return atom(b"udta",atom(b"chpl",body))


def quicktime(offset=8, wide=False, ref=True, count=2, extra=b""):
    names = [b"Intro","Two".encode("utf-16")]
    samples = [num(len(n),2)+n for n in names]
    media = atom(b"mdat",b"".join(samples))
    def table(kind,data):
        return atom(kind,bytes(4)+num(1)+data)
    desc = table(b"stsd", atom(b"tx3g",bytes(12)))
    lengths = atom(b"stsz",bytes(8)+num(count)+b"".join(num(len(s)) for s in samples))
    time = table(b"stts",num(count)+num(12000))
    chunks = table(b"stsc",num(1)+num(2)+num(1))
    offsets = table(b"co64",num(offset,8)) if wide else table(b"stco",num(offset))
    info = atom(b"minf",atom(b"stbl",desc+lengths+time+chunks+offsets))
    mdia = atom(b"mdia",atom(b"mdhd",bytes(12)+num(8000))+info)
    track = atom(b"trak",atom(b"tkhd",bytes(12)+num(2))+mdia)
    audio = atom(b"trak",atom(b"tref",atom(b"chap",num(2)))) if ref else b""
    return media+atom(b"moov",audio+track+extra)


class Embedded(unittest.TestCase):
    def read(self, file):
        with tempfile.TemporaryFile() as stream:
            stream.write(file)
            stream.seek(2)
            rows = embedded_chapters(stream.fileno())
            self.assertEqual(os.lseek(stream.fileno(),0,os.SEEK_CUR),2)
            return rows

    def test_nero(self):
        for version in (0,1):
            self.assertEqual(self.read(atom(b"moov",nero(version))),[(0,"Intro"),(1456,"Two")])

    def test_wide_size_and_display_filter(self):
        content = nero(entries=[(0,b"https://example.invalid"),(100,b"")])
        self.assertEqual(self.read(num(1)+b"moov"+num(16+len(content),8)+content),
                         [(0,"Chapter 1"),(100,"Chapter 2")])

    def test_quicktime(self):
        for wide in (True,False):
            self.assertEqual(self.read(quicktime(wide=wide)),[(0,"Intro"),(1500,"Two")])
        self.assertFalse(self.read(quicktime(ref=False)))
        self.assertFalse(self.read(quicktime(offset=0)))
        self.assertFalse(self.read(quicktime(count=0xffffffff)))
        self.assertEqual(self.read(quicktime(offset=0,extra=nero())),[(0,"Intro"),(1456,"Two")])

    def test_malformed(self):
        for data in (b"",num(5)+b"moov",num(1)+b"moov"+num(2**63,8),quicktime()[:-1],
                     atom(b"moov",nero(entries=((900,b"A"),(100,b"B"))))):
            self.assertEqual(self.read(data),[])
        self.assertEqual(embedded_chapters(-1),[])

    def test_limits_and_no_bulk_reads(self):
        with patch.object(os,"pread",wraps=os.pread) as pread:
            self.assertTrue(self.read(atom(b"mdat",bytes(500000))+atom(b"moov",nero())))
            self.assertLess(sum(c.args[1] for c in pread.call_args_list),200)
            pread.reset_mock()
            self.assertFalse(self.read(atom(b"free",b"")*9000))
            self.assertLessEqual(pread.call_count,8192)
