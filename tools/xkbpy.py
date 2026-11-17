"""A small ctypes binding to libxkbcommon, for gen_layouts.py and check_layouts.py.

Only what those two need: compile a keymap from RMLVO names, press and release keys in an
xkb_state, read the resulting text (with the en_US Compose table, as a Linux desktop does for
dead keys). No third-party Python packages: the library is libxkbcommon.so.0 and the layout data
is xkeyboard-config (/usr/share/X11/xkb).
"""
import ctypes
import ctypes.util

_lib = ctypes.CDLL(ctypes.util.find_library("xkbcommon") or "libxkbcommon.so.0")
_vp, _ci, _cu = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint32


class _Names(ctypes.Structure):
    _fields_ = [(n, ctypes.c_char_p) for n in ("rules", "model", "layout", "variant", "options")]


def _sig(name, res, *args):
    f = getattr(_lib, name)
    f.restype, f.argtypes = res, list(args)
    return f


_context_new = _sig("xkb_context_new", _vp, _ci)
_keymap_new = _sig("xkb_keymap_new_from_names", _vp, _vp, ctypes.POINTER(_Names), _ci)
_state_new = _sig("xkb_state_new", _vp, _vp)
_update_key = _sig("xkb_state_update_key", _ci, _vp, _cu, _ci)
_get_utf8 = _sig("xkb_state_key_get_utf8", _ci, _vp, _cu, ctypes.c_char_p, ctypes.c_size_t)
_get_sym = _sig("xkb_state_key_get_one_sym", _cu, _vp, _cu)
_sym_name = _sig("xkb_keysym_get_name", _ci, _cu, ctypes.c_char_p, ctypes.c_size_t)
_compose_table = _sig("xkb_compose_table_new_from_locale", _vp, _vp, ctypes.c_char_p, _ci)
_compose_state_new = _sig("xkb_compose_state_new", _vp, _vp, _ci)
_compose_feed = _sig("xkb_compose_state_feed", _ci, _vp, _cu)
_compose_status = _sig("xkb_compose_state_get_status", _ci, _vp)
_compose_utf8 = _sig("xkb_compose_state_get_utf8", _ci, _vp, ctypes.c_char_p, ctypes.c_size_t)
_compose_reset = _sig("xkb_compose_state_reset", None, _vp)
_from_name = _sig("xkb_keysym_from_name", _cu, ctypes.c_char_p, _ci)

_CTX = None
COMPOSE_NOTHING, COMPOSE_COMPOSING, COMPOSE_COMPOSED, COMPOSE_CANCELLED = 0, 1, 2, 3
KEY_UP, KEY_DOWN = 0, 1


def _context():
    global _CTX
    if not _CTX:
        _CTX = _context_new(0)
        if not _CTX:
            raise RuntimeError("xkb_context_new failed")
    return _CTX


def keysym_name(sym):
    buf = ctypes.create_string_buffer(64)
    _sym_name(sym, buf, 64)
    return buf.value.decode()


class Layout:
    """One compiled keymap. keycodes are xkb keycodes (evdev code + 8) throughout."""

    def __init__(self, layout, variant="", model="pc105", rules="evdev"):
        names = _Names(rules.encode(), model.encode(), layout.encode(), variant.encode() or None, None)
        self.keymap = _keymap_new(_context(), ctypes.byref(names), 0)
        if not self.keymap:
            raise RuntimeError(f"xkb: no keymap for layout {layout!r} variant {variant!r} model {model!r}")
        self.spec = f"{layout}({variant})" if variant else layout

    def state(self):
        return State(self)


_COMPOSE_TABLE = None


def _compose_table_get():
    global _COMPOSE_TABLE
    if not _COMPOSE_TABLE:
        _COMPOSE_TABLE = _compose_table(_context(), b"en_US.UTF-8", 0)
        if not _COMPOSE_TABLE:
            raise RuntimeError("xkb: no Compose table for en_US.UTF-8 (/usr/share/X11/locale)")
    return _COMPOSE_TABLE


def compose_table():
    return _compose_table_get()


def keysym_from_name(name):
    sym = _from_name(name.encode(), 0)
    if not sym:
        raise ValueError(f"unknown keysym {name!r}")
    return sym


def compose_lookup(table, syms):
    """The text a complete Compose sequence of keysyms produces, or '' if it is not one."""
    st = _compose_state_new(table, 0)
    for sym in syms:
        _compose_feed(st, sym)
    if _compose_status(st) != COMPOSE_COMPOSED:
        return ""
    buf = ctypes.create_string_buffer(32)
    _compose_utf8(st, buf, 32)
    return buf.value.decode()


class State:
    """Key presses in, text out, the way a Linux desktop reads them (dead keys compose)."""

    def __init__(self, layout):
        self.layout = layout
        self.st = _state_new(layout.keymap)
        self.compose = _compose_state_new(_compose_table_get(), 0)

    def update(self, keycode, down):
        _update_key(self.st, keycode, KEY_DOWN if down else KEY_UP)

    def sym(self, keycode):
        return _get_sym(self.st, keycode)

    def raw_utf8(self, keycode):
        """The key's text with no composition ('' for a dead key or a modifier)."""
        buf = ctypes.create_string_buffer(16)
        _get_utf8(self.st, keycode, buf, 16)
        return buf.value.decode()

    def reset_compose(self):
        _compose_reset(self.compose)

    def press(self, keycode):
        """Press a non-modifier key (modifier keys: update()). Returns the text it produced, '' if none
        yet (a dead key or an unfinished compose sequence). Call release() after."""
        self.update(keycode, True)
        sym = self.sym(keycode)
        text = self.raw_utf8(keycode)
        if not sym:
            return ""
        _compose_feed(self.compose, sym)
        status = _compose_status(self.compose)
        if status == COMPOSE_COMPOSED:
            buf = ctypes.create_string_buffer(32)
            _compose_utf8(self.compose, buf, 32)
            _compose_reset(self.compose)
            return buf.value.decode()
        if status == COMPOSE_COMPOSING:
            return ""
        if status == COMPOSE_CANCELLED:
            _compose_reset(self.compose)
            return text     # a sequence that does not exist: xkbcommon drops it, a desktop shows the key
        return text

    def release(self, keycode):
        self.update(keycode, False)
