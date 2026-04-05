"""Config model — load/save JSON, defaults, image rendering."""

import copy, json, os
from .device import (render_file, render_svg, render_text, render_color,
                     hex_to_rgb, IMG_SIZE)
from PIL import Image

CONFIG_DIR  = os.path.expanduser('~/.config/soomfon')
CONFIG_PATH = os.path.join(CONFIG_DIR, 'config.json')
def _find_assets():
    # Development: next to package source
    local = os.path.join(os.path.dirname(__file__), 'assets')
    if os.path.isdir(local):
        return local
    # Installed via .deb
    system = '/usr/share/soomfon/assets'
    if os.path.isdir(system):
        return system
    return local

ASSETS_DIR = _find_assets()

# ── Defaults ──────────────────────────────────────────────────────────────────

def _blank_button():
    return {
        'image':  {'type': 'color', 'bg': '#141414', 'fg': '#ffffff', 'text': '', 'path': ''},
        'action': {'type': 'none'},
    }

def _blank_page(name='Page'):
    return {
        'name':    name,
        'buttons': [_blank_button() for _ in range(6)],
    }

def _icon(path, bg='#141414'):
    return {'type': 'file', 'path': path, 'bg': bg, 'fg': '#ffffff', 'text': '', 'path': path}

def _text_btn(text, bg='#1a1a2e', fg='#ffffff'):
    return {'type': 'text', 'text': text, 'bg': bg, 'fg': fg, 'path': ''}

_MEDIA = os.path.join(ASSETS_DIR, 'media')

def _media_icon(name):
    return _icon(os.path.join(_MEDIA, f'btn_spotify_144_{name}.png'), '#0f0f0f')

# System icon paths
_CHROME   = '/usr/share/icons/hicolor/256x256/apps/google-chrome.png'
_PTYXIS   = '/usr/share/icons/Yaru/256x256/apps/org.gnome.Ptyxis.png'
_TELEGRAM = '/var/lib/flatpak/exports/share/icons/hicolor/256x256/apps/org.telegram.desktop.png'
_SETTINGS = '/usr/share/icons/Yaru/256x256/apps/org.gnome.Settings.png'
_SCREENSHOT = '/usr/share/icons/Yaru/256x256/apps/screenshot-app.png'

def _make_apps_page():
    def _btn(img_cfg, action):
        return {'image': img_cfg, 'action': action}

    chrome_img = _icon(_CHROME, '#1a1a2e') if os.path.exists(_CHROME) else _text_btn('Chrome', '#1a73e8')
    term_img   = _icon(_PTYXIS, '#1a1a2e') if os.path.exists(_PTYXIS) else _text_btn('Terminal', '#1a1a2e')
    tg_img     = _icon(_TELEGRAM, '#1a1a2e') if os.path.exists(_TELEGRAM) else _text_btn('Telegram', '#2ca5e0')
    set_img    = _icon(_SETTINGS, '#1a1a2e') if os.path.exists(_SETTINGS) else _text_btn('Settings', '#333')
    ss_img     = _icon(_SCREENSHOT, '#1a1a2e') if os.path.exists(_SCREENSHOT) else _text_btn('Screenshot', '#333')
    lock_img   = _text_btn('Lock', '#1a1a2e')

    return {
        'name': 'Apps',
        'buttons': [
            _btn(chrome_img,   {'type': 'launch', 'cmd': 'google-chrome'}),
            _btn(term_img,     {'type': 'launch', 'cmd': 'ptyxis --new-window'}),
            _btn(tg_img,       {'type': 'shell',  'cmd': 'flatpak run org.telegram.desktop'}),
            _btn(set_img,      {'type': 'shell',  'cmd': 'gnome-control-center'}),
            _btn(ss_img,       {'type': 'system', 'cmd': 'screenshot'}),
            _btn(lock_img,     {'type': 'system', 'cmd': 'lock'}),
        ],
    }

def _make_media_page():
    def _btn(icon_name, media_cmd):
        return {'image': _media_icon(icon_name), 'action': {'type': 'media', 'cmd': media_cmd}}

    if not os.path.isdir(_MEDIA):
        return _blank_page('Media')

    return {
        'name': 'Media',
        'buttons': [
            _btn('prev',        'Previous'),
            _btn('play_pause',  'PlayPause'),
            _btn('next',        'Next'),
            _btn('volume_down', 'VolumeDown'),
            _btn('volume_mute', 'Mute'),
            _btn('volume_up',   'VolumeUp'),
        ],
    }

DEFAULT_CONFIG = {
    'version':  1,
    'pages':    [_make_apps_page(), _make_media_page()],
    'physical': {
        'left':   {'type': 'page',  'delta': -1},
        'center': {'type': 'media', 'cmd':   'PlayPause'},
        'right':  {'type': 'page',  'delta':  1},
    },
    'brightness': 80,
}

# Named presets the user can load from the UI
PRESETS = {
    'Apps':  _make_apps_page,
    'Media': _make_media_page,
    'Blank': lambda: _blank_page('New Page'),
}


# ── Load / save ───────────────────────────────────────────────────────────────

def load() -> dict:
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                return json.load(f)
        except Exception:
            pass
    return copy.deepcopy(DEFAULT_CONFIG)


def save(cfg: dict):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, 'w') as f:
        json.dump(cfg, f, indent=2)


# ── Helpers ───────────────────────────────────────────────────────────────────

def page_count(cfg: dict) -> int:
    return len(cfg['pages'])


def get_button(cfg: dict, page: int, btn: int) -> dict:
    return cfg['pages'][page]['buttons'][btn]


def set_button(cfg: dict, page: int, btn: int, data: dict):
    cfg['pages'][page]['buttons'][btn] = data


def add_page(cfg: dict, name: str = None) -> int:
    idx  = len(cfg['pages']) + 1
    name = name or f'Page {idx}'
    cfg['pages'].append(_blank_page(name))
    return len(cfg['pages']) - 1


def remove_page(cfg: dict, idx: int):
    if len(cfg['pages']) > 1:
        cfg['pages'].pop(idx)


def render_button_image(btn: dict) -> Image.Image:
    """Render a button config dict to a PIL Image."""
    img_cfg = btn.get('image', {})
    kind    = img_cfg.get('type', 'color')
    bg_hex  = img_cfg.get('bg', '#141414')
    fg_hex  = img_cfg.get('fg', '#ffffff')
    bg      = hex_to_rgb(bg_hex)
    fg      = hex_to_rgb(fg_hex)

    if kind == 'file':
        path = img_cfg.get('path', '')
        if path and os.path.exists(path):
            try:
                return render_file(path, bg)
            except Exception:
                pass
        return render_text('?', bg, fg)

    elif kind == 'text':
        return render_text(img_cfg.get('text', ''), bg, fg)

    else:  # color
        return render_color(bg)


# ── Icon library ──────────────────────────────────────────────────────────────

def get_icon_library() -> list:
    """Return list of (label, path) for all available icons."""
    icons = []

    # Bundled Spotify/media icons
    media_dir = os.path.join(ASSETS_DIR, 'media')
    if os.path.isdir(media_dir):
        for f in sorted(os.listdir(media_dir)):
            if f.lower().endswith(('.png', '.jpg', '.svg')):
                label = (f.replace('btn_spotify_144_', '')
                          .replace('.png', '').replace('.jpg', '')
                          .replace('_', ' ').title())
                icons.append((label, os.path.join(media_dir, f)))

    # Well-known system app icons
    system = [
        ('Chrome',      '/usr/share/icons/hicolor/256x256/apps/google-chrome.png'),
        ('Terminal',    '/usr/share/icons/Yaru/256x256/apps/org.gnome.Ptyxis.png'),
        ('Telegram',    '/var/lib/flatpak/exports/share/icons/hicolor/256x256/apps/org.telegram.desktop.png'),
        ('Settings',    '/usr/share/icons/Yaru/256x256/apps/org.gnome.Settings.png'),
        ('Screenshot',  '/usr/share/icons/Yaru/256x256/apps/screenshot-app.png'),
        ('Files',       '/usr/share/icons/Yaru/256x256/apps/org.gnome.Nautilus.png'),
        ('Calendar',    '/usr/share/icons/Yaru/256x256/apps/org.gnome.Calendar.png'),
        ('Calculator',  '/usr/share/icons/Yaru/256x256/apps/org.gnome.Calculator.png'),
    ]
    for label, path in system:
        if os.path.exists(path):
            icons.append((label, path))

    # Additional hicolor icons
    hicolor = '/usr/share/icons/hicolor/256x256/apps'
    if os.path.isdir(hicolor):
        existing_paths = {p for _, p in icons}
        for f in sorted(os.listdir(hicolor))[:80]:
            p = os.path.join(hicolor, f)
            if p not in existing_paths and f.lower().endswith(('.png', '.svg')):
                label = f.replace('.png', '').replace('.svg', '').replace('-', ' ').replace('.', ' ').title()
                icons.append((label, p))

    return icons


# ── Action descriptions (for UI labels) ───────────────────────────────────────

ACTION_TYPES = [
    ('none',    'No Action'),
    ('launch',  'Launch App'),
    ('shell',   'Run Command'),
    ('media',   'Media Control'),
    ('system',  'System Action'),
    ('page',    'Switch Page'),
    ('macro',   'Macro'),
]

MEDIA_CMDS = [
    ('PlayPause', 'Play / Pause'),
    ('Next',      'Next Track'),
    ('Previous',  'Previous Track'),
    ('VolumeUp',  'Volume Up'),
    ('VolumeDown','Volume Down'),
    ('Mute',      'Mute Toggle'),
]

SYSTEM_CMDS = [
    ('lock',       'Lock Screen'),
    ('screenshot', 'Screenshot'),
    ('logout',     'Log Out'),
]

MACRO_STEP_TYPES = [
    ('key',   'Key Combo'),
    ('text',  'Type Text'),
    ('shell', 'Run Command'),
    ('delay', 'Delay (ms)'),
]


def action_label(action: dict) -> str:
    """One-line description of an action for display."""
    t = action.get('type', 'none')
    if t == 'none':     return '—'
    if t == 'launch':   return f"Launch: {action.get('cmd', '')}"
    if t == 'shell':    return f"Run: {action.get('cmd', '')[:30]}"
    if t == 'media':    return f"Media: {action.get('cmd', '')}"
    if t == 'system':   return f"System: {action.get('cmd', '')}"
    if t == 'page':
        d = action.get('delta')
        i = action.get('index')
        if d == -1:  return 'Previous Page'
        if d ==  1:  return 'Next Page'
        if i is not None: return f'Go to Page {i + 1}'
        return 'Switch Page'
    if t == 'macro':
        n = len(action.get('steps', []))
        return f'Macro ({n} step{"s" if n != 1 else ""})'
    return t
