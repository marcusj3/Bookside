"""Small MPRIS endpoint for the audio worker. No account, book or file identifiers."""
import ctypes as c
from collections import deque

ROOT = b"org.mpris.MediaPlayer2"
PLAYER = ROOT + b".Player"
NAME = ROOT + b".Bookside"
PATH = b"/org/mpris/MediaPlayer2"
COMMANDS = {b"PlayPause": "toggle", b"Play": "play", b"Pause": "pause",
            b"Next": "forward", b"Previous": "back", b"Seek": "seek"}
BASE = {
    b"Identity": ("s", "'Bookside'"), b"CanQuit": ("b", "false"),
    b"CanRaise": ("b", "false"), b"HasTrackList": ("b", "false"),
    b"SupportedUriSchemes": ("as", "@as []"), b"SupportedMimeTypes": ("as", "@as []"),
}
CONTROLS = {
    b"PlaybackStatus": ("s", "'Playing'"),
    b"CanControl": ("b", "true"), b"CanPlay": ("b", "true"), b"CanPause": ("b", "true"),
    b"CanGoNext": ("b", "true"), b"CanGoPrevious": ("b", "true"), b"CanSeek": ("b", "true"),
    b"Rate": ("d", "1.0"), b"MaximumRate": ("d", "1.0"), b"MinimumRate": ("d", "1.0"),
    b"Metadata": ("a{sv}", "{'mpris:trackid': <objectpath '/org/mpris/MediaPlayer2/Book'>, 'xesam:title': <'Bookside'>}"),
}


def interface(name, properties, methods=()):
    props = "".join(f'<property name="{key.decode()}" type="{kind}" access="read"/>'
                    for key, (kind, _) in properties.items())
    calls = "".join(
        '<method name="Seek"><arg name="Offset" type="x" direction="in"/></method>'
        if key == b"Seek" else f'<method name="{key.decode()}"/>' for key in methods)
    return f'<interface name="{name.decode()}">{calls}{props}</interface>'


XML = ("<node>"+interface(ROOT, BASE)+interface(PLAYER, CONTROLS, COMMANDS)+"</node>").encode()
P, S, I, U = c.c_void_p, c.c_char_p, c.c_int, c.c_uint
Method = c.CFUNCTYPE(None, P, S, S, S, S, P, P, P)
Property = c.CFUNCTYPE(P, P, S, S, S, S, P, P)
BusEvent = c.CFUNCTYPE(None, P, S, P)
Input = c.CFUNCTYPE(I, I, I, P)
Tick = c.CFUNCTYPE(I, P)


class Table(c.Structure):
    _fields_ = [("call", Method), ("get", Property), ("set", P), ("reserved", P*8)]


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class MediaKeys:
    """Dispatch D-Bus on the worker's own thread alongside its existing command pipe."""
    def __init__(self, fd, gio="libgio-2.0.so.0", glib="libglib-2.0.so.0"):
        g, io = c.CDLL(glib), c.CDLL(gio)
        self.iterate = bind(g, "g_main_context_iteration", I, P, I)
        self.remove = bind(g, "g_source_remove", I, U)
        self.parse = bind(g, "g_variant_parse", P, P, S, P, P, P)
        self.child = bind(g, "g_variant_get_child_value", P, P, c.c_size_t)
        self.int64 = bind(g, "g_variant_get_int64", c.c_int64, P)
        self.unref = bind(g, "g_variant_unref", None, P)
        watch = bind(g, "g_unix_fd_add", U, I, I, Input, P)
        timer = bind(g, "g_timeout_add", U, U, Tick, P)
        node = bind(io, "g_dbus_node_info_new_for_xml", P, S, P)
        self.lookup = bind(io, "g_dbus_node_info_lookup_interface", P, P, S)
        self.release = bind(io, "g_dbus_node_info_unref", None, P)
        self.register = bind(io, "g_dbus_connection_register_object", U, P,S,P,P,P,P,P)
        self.unregister = bind(io, "g_dbus_connection_unregister_object", I, P,U)
        self.no_exit = bind(io, "g_dbus_connection_set_exit_on_close", None, P,I)
        self.reply = bind(io, "g_dbus_method_invocation_return_value", None, P,P)
        self.error = bind(io, "g_dbus_method_invocation_return_dbus_error", None, P,S,S)
        self.emit = bind(io, "g_dbus_connection_emit_signal", I, P,S,S,S,S,P,P)
        own = bind(io, "g_bus_own_name", U, I,S,U,BusEvent,BusEvent,BusEvent,P,P)
        self.unown = bind(io, "g_bus_unown_name", None, U)
        self.node = node(XML, None)
        if not self.node:
            raise RuntimeError("Media controls unavailable")
        self.connection = None
        self.registrations = []
        self.active = self.pipe = self.tick = False
        self.commands = deque()
        self.status = "'Playing'"
        self.table = Table(Method(self._call), Property(self._get))
        self.callbacks = (BusEvent(self._bus), BusEvent(self._acquired), BusEvent(self._lost))
        self.input_cb, self.timer_cb = Input(self._input), Tick(self._tick)
        self.reader = watch(fd, 1 | 8 | 16, self.input_cb, None)
        self.timer = timer(1000, self.timer_cb, None)
        # Session bus only. Do not queue behind an existing player of the same name.
        self.owner = own(2, NAME, 4, *self.callbacks, None, None) if self.reader and self.timer else 0
        if not self.owner:
            self.close()
            raise RuntimeError("Media controls unavailable")

    def _bus(self, conn, *_):
        self.no_exit(conn, 0)
        self.connection = conn
        for name in (ROOT, PLAYER):
            handle = self.register(conn, PATH, self.lookup(self.node, name),
                                   c.byref(self.table), None, None, None)
            if handle:
                self.registrations.append(handle)

    def _acquired(self, conn, *_):
        self.active = len(self.registrations) == 2

    def _lost(self, conn, *_):
        self.active = False
        self.commands.clear()
        if not conn:
            self.connection = None

    def _call(self, conn, sender, path, iface, name, params, invocation, data):
        if not self.active or iface != PLAYER or name not in COMMANDS or len(self.commands) >= 8:
            self.error(invocation, b"org.freedesktop.DBus.Error.Failed", b"Player unavailable")
            return
        if name == b"Seek":
            # GDBus validates the signed 64-bit microsecond argument against XML.
            child = self.child(params, 0)
            try:
                offset = self.int64(child)
            finally:
                self.unref(child)
            self.commands.append(("seek", offset))
        else:
            self.commands.append(COMMANDS[name])
        self.reply(invocation, None)

    def _get(self, conn, sender, path, iface, key, error, data):
        props = BASE if iface == ROOT else CONTROLS
        value = self.status if key == b"PlaybackStatus" else props[key][1]
        if key in (b"Rate",b"MinimumRate",b"MaximumRate"):
            value = str(getattr(self,"speed",10)/10)
        return self.parse(None, value.encode(), None, None, None)

    def update(self, playing, speed=10):
        if getattr(self,"speed",10) != speed:
            self.speed = speed
            if self.active:
                values = ", ".join(f"'{key}': <{speed/10}>" for key in ("Rate","MinimumRate","MaximumRate"))
                value = "('org.mpris.MediaPlayer2.Player', {"+values+"}, @as [])"
                self.emit(self.connection, None, PATH, b"org.freedesktop.DBus.Properties",
                          b"PropertiesChanged", self.parse(None, value.encode(), None, None, None), None)
        status = "'Playing'" if playing else "'Paused'"
        if status != self.status:
            self.status = status
            if self.active:
                value = "('org.mpris.MediaPlayer2.Player', {'PlaybackStatus': <"+status+">}, @as [])"
                self.emit(self.connection, None, PATH, b"org.freedesktop.DBus.Properties",
                          b"PropertiesChanged", self.parse(None, value.encode(), None, None, None), None)

    def _input(self, *_):
        self.pipe = True
        return 1

    def _tick(self, *_):
        self.tick = True
        return 1

    def wait(self):
        while not (self.pipe or self.tick or self.commands):
            self.iterate(None, 1)
        if self.pipe:
            self.pipe = False
            return "pipe"
        if self.commands:
            return self.commands.popleft()
        self.tick = False
        return ""

    def close(self):
        for source in (self.reader, self.timer):
            if source:
                self.remove(source)
        if self.connection:
            for handle in self.registrations:
                self.unregister(self.connection, handle)
        if self.owner:
            self.unown(self.owner)
        self.release(self.node)
