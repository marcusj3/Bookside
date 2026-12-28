"""Isolated audio worker. Only local MP4 or MP3 audio, no UI or network source."""
import ctypes as c
import json
import os
from pathlib import Path
import select
import sys
import time
import tempfile

SECOND = 1_000_000_000
TIME = 3  # GST_FORMAT_TIME
NULL, PAUSED, PLAYING = 1, 3, 4


class Audio:
    def __init__(self, path, sink="pulsesink", library="libgstreamer-1.0.so.0", mp3=False):
        gst = c.CDLL(library)
        ptr, integer, string = c.c_void_p, c.c_int, c.c_char_p

        def bind(name, result, *args):
            fn = getattr(gst, "gst_"+name)
            fn.restype, fn.argtypes = result, args
            return fn

        bind("init", None, ptr, ptr)(None, None)
        self.state = bind("element_set_state", integer, ptr, integer)
        self.wait = bind("element_get_state", integer, ptr, ptr, ptr, c.c_uint64)
        self.query = bind("element_query_position", integer, ptr, integer, ptr)
        self.duration = bind("element_query_duration", integer, ptr, integer, ptr)
        self.jump = bind("element_seek", integer, ptr, c.c_double, integer, integer,
                         integer, c.c_int64, integer, c.c_int64)
        self.speed = 10  # Tenths, to avoid accumulating floating point error.
        self.terminal = bind("bus_timed_pop_filtered", ptr, ptr, c.c_uint64, integer)
        self.release = bind("object_unref", None, ptr)
        self.release_msg = bind("message_unref", None, ptr)
        # Explicit, audio-only graph. No URI handlers, playlist loading or video output.
        demux = "mpegaudioparse" if mp3 else "qtdemux name=mp4 mp4.audio_0"
        queue = "queue max-size-time=5000000000 max-size-buffers=400" if mp3 else "queue"
        tempo = bind("element_factory_find", ptr, string)(b"scaletempo")
        self.speed_available = bool(tempo)
        if tempo:
            self.release(tempo)
        stretch = "scaletempo ! " if tempo else ""
        graph = ("filesrc name=book ! "+demux+" ! "+queue+" ! "
                 "decodebin ! audioconvert ! audioresample ! "+stretch+sink)
        error = ptr()
        self.pipe = bind("parse_launch", ptr, string, ptr)(graph.encode(), c.byref(error))
        if not self.pipe or error.value:
            raise RuntimeError("Missing GStreamer elements. Check MP4/MP3, audio and PulseAudio plugins.")
        src = bind("bin_get_by_name", ptr, ptr, string)(self.pipe, b"book")
        bind("util_set_object_arg", None, ptr, string, string)(src, b"location", os.fsencode(path))
        self.release(src)
        self.bus = bind("element_get_bus", ptr, ptr)(self.pipe)
        self.playing = False
        self.set_state(False)
        # MP3 parsers may need to buffer several frames to estimate duration.
        for attempt in range(21):
            try:
                self.length = self.seconds(self.duration)
                break
            except RuntimeError:
                if not mp3 or attempt == 20:
                    raise
                time.sleep(.05)
        if self.length <= 0:
            raise RuntimeError("Cannot read duration. Choose a completed M4B, M4A or MP3.")

    def seconds(self, query):
        ns = c.c_int64()
        if not query(self.pipe, TIME, c.byref(ns)) or ns.value < 0:
            raise RuntimeError("Audio timeline unavailable.")
        return ns.value / SECOND

    def set_state(self, playing):
        if (not self.state(self.pipe, PLAYING if playing else PAUSED)
                or self.wait(self.pipe, None, None, 6*SECOND) != 1):
            raise RuntimeError("Cannot play this file. Check audio codec support and audio output.")
        self.playing = playing

    def seek(self, seconds, speed=None):
        target = max(0, min(seconds, self.length-0.1))
        rate = self.speed if speed is None else speed
        # FLUSH | ACCURATE with SET start and unchanged stop. All timestamps
        # remain in media time even when scaletempo changes wall-clock duration.
        if (not self.jump(self.pipe, rate/10, TIME, 3, 1, int(target*SECOND), 0, -1)
                or self.wait(self.pipe, None, None, 5*SECOND) != 1):
            raise RuntimeError("This download could not seek.")
        self.speed = rate

    def change_speed(self, speed):
        if not self.speed_available or type(speed) is not int or not 5 <= speed <= 20:
            return False
        if speed != self.speed:
            try:
                self.seek(self.seconds(self.query), speed)
            except RuntimeError:
                return False
        return True

    def close(self):
        self.state(self.pipe, NULL)
        self.release(self.bus)
        self.release(self.pipe)


def checkpoint(file, seconds, updated_ms=None, *, finished=False):
    try:
        with tempfile.NamedTemporaryFile("w", dir=file.parent, delete=False) as out:
            temp = Path(out.name)
            json.dump({"seconds": seconds, "finished": True} if finished else {"seconds": seconds}, out)
        if updated_ms is not None:
            stamp = updated_ms * 1_000_000
            os.utime(temp, ns=(stamp, stamp))
        temp.replace(file)
        return True
    except OSError:
        return False


def media_controls():
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    try:
        # This worker runs with python -I. Load the signed sibling by its exact path.
        import runpy
        module = runpy.run_path(str(Path(__file__).with_name("media_keys.py")))
        return module["MediaKeys"](sys.stdin.fileno())
    except (OSError, AttributeError, RuntimeError, ImportError, ValueError):
        return None


def transport(audio, command):
    if command in ("pause", "play", "toggle"):
        target = not audio.playing if command == "toggle" else command == "play"
        if target != audio.playing:
            audio.set_state(target)
    elif command in ("back", "forward"):
        # Read at the gesture, since the last status sample can be a second old.
        position = audio.seconds(audio.query)
        audio.seek(position + (30 if command == "forward" else -30))


def report_position(fd, position, length, since):
    if fd is None or not 0 < position < length:
        return
    import struct
    try:
        os.write(fd, struct.pack("!QQQ", int(position*1000), int(length*1000), since))
    except OSError:
        pass  # An absent listener must never interrupt playback.


def choose_resume(local_seconds, length, cloud):
    if cloud is None:
        return local_seconds, ""
    ms, runtime, updated, local_updated = cloud
    length_ms = int(length*1000)
    if abs(runtime-length_ms) > min(5000, length_ms//100) or ms >= length_ms:
        return local_seconds, "mismatch"
    if not updated:
        return local_seconds, "empty"
    if int(local_seconds*1000) == ms:
        return local_seconds, "same"
    if updated > local_updated:
        return ms/1000, "remote"
    return local_seconds, "local"


def suspend_seconds():
    # Linux BOOTTIME includes suspend. MONOTONIC and wall-clock corrections do not.
    if not hasattr(time, "CLOCK_BOOTTIME"):
        return 0
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.monotonic()


def preferred_speed(path):
    try:
        if not path.is_symlink() and path.is_file() and path.stat().st_size<=2:
            value = int(path.read_bytes())
            if 5 <= value <= 20:
                return value
    except (OSError,ValueError):
        pass
    return 10


def remember_speed(path, value):
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
            temp = Path(out.name)
            out.write(str(value).encode())
        temp.replace(path)
        return True
    except OSError:
        return False


def worker(path, resume, bookmark, event_fd=None, cloud=None, **options):
    audio = Audio(path, **options)
    saved = time.monotonic()
    media = None
    try:
        resume, handoff = choose_resume(resume, audio.length, cloud)
        if 0 < resume < audio.length:
            audio.seek(resume)
        speed_file = Path(bookmark).parent / "playback-speed"
        speed = 10
        available = audio.speed_available is True
        preference_speed = preferred_speed(speed_file) if available else 10
        if preference_speed != 10 and audio.change_speed(preference_speed):
            speed = preference_speed
        since = time.time_ns() // 1_000_000
        updated = since
        revision = 0
        slept = suspend_seconds()
        audio.set_state(True)
        media = media_controls()
        command, reply = "status", True
        writable = checkpoint(bookmark, resume) if handoff == "remote" else True
        paused_at = None
        media_count, last_media = 0, ""
        seek_forward = seek_back = 0
        preference = Path(bookmark).parent / "play-as-toggle"
        play_as_toggle = preference.is_file() and not preference.is_symlink()
        while True:
            now_slept = suspend_seconds()
            if event_fd is not None and now_slept - slept > 5:
                revision += 1
                if audio.playing:
                    audio.set_state(False)
                    before_sleep = audio.seconds(audio.query)
                    writable = checkpoint(bookmark, before_sleep, updated)
                    paused_at = before_sleep if writable else None
            slept = now_slept
            applied = False
            speed_saved = True
            if reply and isinstance(command,str) and command.startswith("speed "):
                value = command[6:]
                if value in {str(i) for i in range(5,21)} and available and audio.change_speed(int(value)):
                    speed = int(value)
                    speed_saved = remember_speed(speed_file,speed)
                    revision += 1
                    if not audio.playing and paused_at is not None:
                        paused_at = audio.seconds(audio.query)
            if reply and isinstance(command, str) and command.startswith("syncSeek "):
                _, expected, offset, stamp = command.split()
                if int(expected) == revision and 0 <= int(offset) < int(audio.length*1000):
                    audio.seek(int(offset)/1000)
                    updated = int(stamp)
                    since = time.time_ns() // 1_000_000
                    revision += 1
                    applied = True
            if reply and command in ("enablePlayToggle", "disablePlayToggle"):
                enabled = command == "enablePlayToggle"
                if enabled != play_as_toggle:
                    try:
                        if enabled:
                            preference.touch(mode=0o600, exist_ok=False)
                        else:
                            preference.unlink(missing_ok=True)
                        play_as_toggle = enabled
                    except OSError:
                        pass  # The caller checks the actual setting in the reply.
            if not reply and isinstance(command, tuple) and command[0] == "seek":
                # Only move on signed MPRIS requests. Never infer a hold from Next/Previous.
                offset = command[1]
                media_count += 1
                last_media = "seek"
                if offset:
                    seek_forward += int(offset > 0)
                    seek_back += int(offset < 0)
                    last_media = "seekForward" if offset > 0 else "seekBack"
                    step = max(-5_000_000, min(5_000_000, offset)) / 1_000_000
                    audio.seek(audio.seconds(audio.query) + step)
            elif not reply and command in ("play", "pause", "toggle", "forward", "back"):
                media_count += 1
                last_media = command
                if play_as_toggle and command == "play":
                    command = "toggle"
            was_playing = audio.playing
            shelving = reply and command == "shelve"
            transport(audio, "pause" if shelving else command)
            if not was_playing and audio.playing:
                since = time.time_ns() // 1_000_000
            if media:
                media.update(audio.playing, speed)
            position = audio.seconds(audio.query)
            # ERROR or EOS. A decoding failure must never clear a bookmark.
            msg = audio.terminal(audio.bus, 0, 3)
            if msg:
                audio.release_msg(msg)
                if position < audio.length-0.25:
                    raise RuntimeError("Audio stopped before the end of the book.")
                checkpoint(bookmark, 0, finished=True)
                return
            moved = (was_playing != audio.playing or command in ("forward","back")
                     or isinstance(command, tuple))
            if moved:
                revision += 1
            if not applied and (moved or audio.playing):
                updated = time.time_ns() // 1_000_000
            # A paused heartbeat or late Stop must not make an old bookmark look new.
            if applied or moved or (audio.playing and time.monotonic()-saved >= 10):
                writable = checkpoint(bookmark, position, updated) if applied else checkpoint(bookmark, position)
                paused_at = position if writable and not audio.playing else None
                saved = time.monotonic()
            # Preserve a paused bookmark's age. Retry a failed save before closing.
            if shelving and not writable:
                writable = checkpoint(bookmark, position, updated)
            if (was_playing or shelving) and not audio.playing and writable:
                report_position(event_fd, position, audio.length, since)
            if reply:
                print(json.dumps(dict(status="Playing" if audio.playing else "Paused",
                                      speed=speed,speedAvailable=available,speedSaved=speed_saved,
                                      position=int(position),length=int(audio.length),
                                      position_ms=int(position*1000),length_ms=int(audio.length*1000),
                                      syncRevision=revision,syncUpdated=updated,syncApplied=applied,
                                      handoff=handoff,saved=writable,playAsToggle=play_as_toggle,mediaCount=media_count,lastMedia=last_media,
                                      seekForward=seek_forward,seekBack=seek_back,
                                      mediaKeys=bool(media and media.active))), flush=True)
            if shelving and writable and not audio.playing:
                return
            # Only pipe commands have a reply. A headset event must never leave a
            # stale JSON response waiting for the next Decky status request.
            command = media.wait() if media else ("pipe" if select.select([sys.stdin], [], [], 1)[0] else "")
            reply = command == "pipe"
            if reply:
                command = sys.stdin.readline().strip()
                if command in ("", "stop"):
                    final = audio.seconds(audio.query)
                    if final == paused_at or checkpoint(bookmark, final):
                        report_position(event_fd, final, audio.length, since)
                    return
    finally:
        if media:
            media.close()
        audio.close()


if __name__ == "__main__":
    try:
        os.umask(0o077)
        fd, resume, bookmark, mp3, *options = json.loads(sys.stdin.readline())
        event = os.environ.get("BOOKSIDE_POSITION_FD")
        worker(f"/proc/self/fd/{int(fd)}", float(resume), Path(bookmark),
               event_fd=int(event) if event else None, cloud=options[0] if options else None,
               mp3=mp3 is True)
    except RuntimeError as exc:
        print(json.dumps({"error":str(exc)}), flush=True)
        sys.exit(1)
    except OSError:
        print(json.dumps({"error":"Check GStreamer and the local download."}), flush=True)
        sys.exit(1)
