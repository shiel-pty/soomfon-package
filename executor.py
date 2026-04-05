"""Execute button actions."""

import subprocess, time, os

# ── Key simulation via evdev uinput ──────────────────────────────────────────

_uinput = None

def _get_uinput():
    global _uinput
    if _uinput is not None:
        return _uinput
    try:
        import evdev, evdev.uinput, evdev.ecodes as e
        _uinput = evdev.uinput.UInput(name='soomfon-macro')
        return _uinput
    except Exception:
        return None

# Map friendly key names → evdev keycodes
_KEY_MAP = {}
def _build_keymap():
    try:
        import evdev.ecodes as e
        _KEY_MAP.update({
            'ctrl':  e.KEY_LEFTCTRL,   'lctrl':  e.KEY_LEFTCTRL,
            'rctrl': e.KEY_RIGHTCTRL,  'shift':  e.KEY_LEFTSHIFT,
            'lshift':e.KEY_LEFTSHIFT,  'rshift': e.KEY_RIGHTSHIFT,
            'alt':   e.KEY_LEFTALT,    'lalt':   e.KEY_LEFTALT,
            'ralt':  e.KEY_RIGHTALT,   'super':  e.KEY_LEFTMETA,
            'meta':  e.KEY_LEFTMETA,   'win':    e.KEY_LEFTMETA,
            'tab':   e.KEY_TAB,        'enter':  e.KEY_ENTER,
            'esc':   e.KEY_ESC,        'escape': e.KEY_ESC,
            'space': e.KEY_SPACE,      'backspace': e.KEY_BACKSPACE,
            'delete':e.KEY_DELETE,     'home':   e.KEY_HOME,
            'end':   e.KEY_END,        'pgup':   e.KEY_PAGEUP,
            'pgdn':  e.KEY_PAGEDOWN,   'up':     e.KEY_UP,
            'down':  e.KEY_DOWN,       'left':   e.KEY_LEFT,
            'right': e.KEY_RIGHT,      'print':  e.KEY_SYSRQ,
            **{f'f{i}': getattr(e, f'KEY_F{i}') for i in range(1, 13)},
            **{c: getattr(e, f'KEY_{c.upper()}') for c in 'abcdefghijklmnopqrstuvwxyz'},
            **{str(i): getattr(e, f'KEY_{i}') for i in range(10)},
        })
    except Exception:
        pass

_build_keymap()


def send_key_combo(combo: str):
    """Press a key combo like 'ctrl+c', 'super+l', 'ctrl+shift+t'."""
    ui = _get_uinput()
    if ui is None:
        return
    try:
        import evdev.ecodes as e
        keys = [_KEY_MAP.get(k.strip().lower()) for k in combo.split('+')]
        keys = [k for k in keys if k is not None]
        for k in keys:
            ui.write(e.EV_KEY, k, 1)
        ui.syn()
        time.sleep(0.05)
        for k in reversed(keys):
            ui.write(e.EV_KEY, k, 0)
        ui.syn()
    except Exception as ex:
        print(f'[key] {ex}')


def type_text(text: str):
    """Type text via uinput (basic ASCII only)."""
    ui = _get_uinput()
    if ui is None:
        return
    try:
        import evdev.ecodes as e
        for ch in text:
            code = _KEY_MAP.get(ch.lower())
            if code is None:
                continue
            needs_shift = ch.isupper() or ch in '!@#$%^&*()_+{}|:"<>?~'
            if needs_shift:
                ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
            ui.write(e.EV_KEY, code, 1); ui.syn()
            ui.write(e.EV_KEY, code, 0); ui.syn()
            if needs_shift:
                ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
            ui.syn()
            time.sleep(0.02)
    except Exception as ex:
        print(f'[type] {ex}')


# ── Media control ─────────────────────────────────────────────────────────────

def _mpris_players():
    try:
        r = subprocess.run(
            ['dbus-send', '--session', '--print-reply',
             '--dest=org.freedesktop.DBus', '/org/freedesktop/DBus',
             'org.freedesktop.DBus.ListNames'],
            capture_output=True, text=True, timeout=2)
        return [l.strip().strip('"')
                for l in r.stdout.splitlines()
                if 'org.mpris.MediaPlayer2.' in l]
    except Exception:
        return []


def media(cmd: str):
    if cmd in ('VolumeUp', 'VolumeDown'):
        sign = '+' if cmd == 'VolumeUp' else '-'
        subprocess.Popen(['pactl', 'set-sink-volume', '@DEFAULT_SINK@', f'{sign}5%'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    if cmd == 'Mute':
        subprocess.Popen(['pactl', 'set-sink-mute', '@DEFAULT_SINK@', 'toggle'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    players = _mpris_players()
    if players:
        subprocess.Popen(
            ['dbus-send', '--session', '--print-reply',
             f'--dest={players[0]}', '/org/mpris/MediaPlayer2',
             f'org.mpris.MediaPlayer2.Player.{cmd}'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── System actions ────────────────────────────────────────────────────────────

def system_action(cmd: str):
    if cmd == 'lock':
        subprocess.Popen(['loginctl', 'lock-session'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif cmd == 'screenshot':
        subprocess.Popen(
            ['gdbus', 'call', '--session',
             '--dest', 'org.gnome.Shell',
             '--object-path', '/org/gnome/Shell',
             '--method', 'org.gnome.Shell.Eval',
             'Main.screenshotUI.open()'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif cmd == 'logout':
        subprocess.Popen(['gnome-session-quit', '--logout', '--no-prompt'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ── Macro ─────────────────────────────────────────────────────────────────────

def run_macro(steps: list):
    for step in steps:
        t = step.get('type')
        if   t == 'key':   send_key_combo(step.get('combo', ''))
        elif t == 'text':  type_text(step.get('value', ''))
        elif t == 'shell': subprocess.Popen(step.get('cmd', ''), shell=True)
        elif t == 'delay': time.sleep(step.get('ms', 100) / 1000)


# ── Main dispatcher ───────────────────────────────────────────────────────────

def execute(action: dict, on_page_change=None, current_page: int = 0, page_count: int = 1):
    """Execute an action dict. on_page_change(new_index) called for page actions."""
    if action is None:
        return
    t = action.get('type', 'none')

    if t == 'none':
        pass
    elif t == 'launch':
        cmd = action.get('cmd', '')
        if cmd:
            subprocess.Popen(cmd.split(), stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    elif t == 'shell':
        cmd = action.get('cmd', '')
        if cmd:
            subprocess.Popen(cmd, shell=True, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    elif t == 'media':
        media(action.get('cmd', 'PlayPause'))
    elif t == 'system':
        system_action(action.get('cmd', ''))
    elif t == 'page':
        if on_page_change:
            idx = action.get('index')
            if idx is not None:
                new = idx
            else:
                new = current_page + action.get('delta', 1)
            new = max(0, min(page_count - 1, new))
            on_page_change(new)
    elif t == 'macro':
        import threading
        threading.Thread(target=run_macro, args=(action.get('steps', []),),
                         daemon=True).start()
