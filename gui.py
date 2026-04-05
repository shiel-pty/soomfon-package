"""GTK4 + Adwaita GUI for Soomfon Stream Controller.

The GUI is a pure config editor. The background daemon keeps the device
active. If the daemon is not running, the GUI offers to start it.
"""

import threading, copy, os, re, subprocess, signal
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Gdk', '4.0')
from gi.repository import Gtk, Adw, GLib, GdkPixbuf, Gdk, Gio

from . import config as cfg
from .config import render_button_image
from . import daemon as dmn

# ── PIL → GdkPixbuf ──────────────────────────────────────────────────────────

def pil_to_pixbuf(img, size=80):
    img = img.convert('RGB').resize((size, size))
    data = img.tobytes()
    return GdkPixbuf.Pixbuf.new_from_data(
        data, GdkPixbuf.Colorspace.RGB, False, 8,
        img.width, img.height, img.width * 3,
    )

from .device import hex_to_rgb

def hex_to_gdk(h: str) -> Gdk.RGBA:
    r, g, b = hex_to_rgb(h)
    c = Gdk.RGBA()
    c.red = r / 255; c.green = g / 255; c.blue = b / 255; c.alpha = 1.0
    return c

def gdk_to_hex(c: Gdk.RGBA) -> str:
    return '#{:02x}{:02x}{:02x}'.format(
        int(c.red * 255), int(c.green * 255), int(c.blue * 255))


# ── Installed app discovery ───────────────────────────────────────────────────

def _parse_desktop(path: str) -> dict | None:
    name = exec_cmd = icon = app_type = None
    no_display = hidden = False
    in_entry = False
    try:
        with open(path, 'r', errors='replace') as f:
            for line in f:
                line = line.strip()
                if line == '[Desktop Entry]':
                    in_entry = True
                elif line.startswith('[') and in_entry:
                    break
                if not in_entry:
                    continue
                if line.startswith('Name=') and name is None:
                    name = line[5:]
                elif line.startswith('Exec=') and exec_cmd is None:
                    cmd = re.sub(r'%[a-zA-Z]', '', line[5:]).strip()
                    exec_cmd = cmd
                elif line.startswith('Icon=') and icon is None:
                    icon = line[5:]
                elif line.startswith('Type='):
                    app_type = line[5:]
                elif line == 'NoDisplay=true':
                    no_display = True
                elif line == 'Hidden=true':
                    hidden = True
    except Exception:
        return None
    if no_display or hidden or not name or not exec_cmd:
        return None
    if app_type and app_type != 'Application':
        return None
    return {'name': name, 'exec': exec_cmd, 'icon': icon}


def get_installed_apps() -> list:
    dirs = [
        '/usr/share/applications',
        os.path.expanduser('~/.local/share/applications'),
        '/var/lib/flatpak/exports/share/applications',
        os.path.expanduser('~/.local/share/flatpak/exports/share/applications'),
    ]
    apps, seen = [], set()
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fname in sorted(os.listdir(d)):
            if not fname.endswith('.desktop'):
                continue
            app = _parse_desktop(os.path.join(d, fname))
            if app and app['name'] not in seen:
                seen.add(app['name'])
                apps.append(app)
    return sorted(apps, key=lambda a: a['name'].lower())


def _resolve_icon_path(icon_name: str | None) -> str | None:
    if not icon_name:
        return None
    if os.path.isabs(icon_name) and os.path.exists(icon_name):
        return icon_name
    for theme in ('hicolor', 'Yaru'):
        for size in ('256x256', '128x128', '64x64', '48x48'):
            for ext in ('.png', '.svg'):
                p = f'/usr/share/icons/{theme}/{size}/apps/{icon_name}{ext}'
                if os.path.exists(p):
                    return p
    flatpak = f'/var/lib/flatpak/exports/share/icons/hicolor/256x256/apps/{icon_name}.png'
    if os.path.exists(flatpak):
        return flatpak
    return None


# ── Button card ───────────────────────────────────────────────────────────────

class ButtonCard(Gtk.Button):
    def __init__(self, index: int, on_click):
        super().__init__()
        self._idx = index
        self.add_css_class('card')
        self.set_size_request(120, 130)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(10); box.set_margin_bottom(10)
        box.set_margin_start(10); box.set_margin_end(10)
        box.set_valign(Gtk.Align.CENTER)

        self._image = Gtk.Image()
        self._image.set_pixel_size(88)
        box.append(self._image)

        self._label = Gtk.Label()
        self._label.set_max_width_chars(13)
        self._label.set_ellipsize(3)
        self._label.add_css_class('caption')
        box.append(self._label)

        num = Gtk.Label(label=str(index + 1))
        num.add_css_class('caption')
        num.add_css_class('dim-label')
        box.append(num)

        self.set_child(box)
        self.connect('clicked', lambda _: on_click(self._idx))

    def update(self, btn_cfg: dict):
        img = render_button_image(btn_cfg)
        self._image.set_from_pixbuf(pil_to_pixbuf(img, 88))
        self._label.set_text(cfg.action_label(btn_cfg.get('action', {})))


# ── Macro step row ────────────────────────────────────────────────────────────

class MacroStepRow(Adw.ActionRow):
    def __init__(self, step: dict, on_delete):
        super().__init__()
        self._step = step

        type_model = Gtk.StringList.new([lbl for _, lbl in cfg.MACRO_STEP_TYPES])
        type_combo = Gtk.DropDown(model=type_model)
        keys = [k for k, _ in cfg.MACRO_STEP_TYPES]
        cur_type = step.get('type', 'key')
        type_combo.set_selected(keys.index(cur_type) if cur_type in keys else 0)

        self._val = Gtk.Entry()
        self._val.set_width_chars(20)
        ph = {'key': 'e.g. ctrl+c', 'text': 'text to type',
              'shell': 'command', 'delay': 'milliseconds'}
        self._val.set_placeholder_text(ph.get(cur_type, ''))
        if cur_type == 'key':    self._val.set_text(step.get('combo', ''))
        elif cur_type == 'text': self._val.set_text(step.get('value', ''))
        elif cur_type == 'shell':self._val.set_text(step.get('cmd', ''))
        elif cur_type == 'delay':self._val.set_text(str(step.get('ms', 100)))

        del_btn = Gtk.Button(icon_name='user-trash-symbolic')
        del_btn.add_css_class('flat')
        del_btn.add_css_class('destructive-action')
        del_btn.connect('clicked', lambda _: on_delete(self))

        row_box = Gtk.Box(spacing=8)
        row_box.set_valign(Gtk.Align.CENTER)
        row_box.append(type_combo)
        row_box.append(self._val)
        row_box.append(del_btn)
        self.add_suffix(row_box)

        def _type_changed(dd, _):
            t = keys[dd.get_selected()]
            self._step['type'] = t
            self._val.set_placeholder_text(ph.get(t, ''))
            self._write_value()

        type_combo.connect('notify::selected', _type_changed)
        self._val.connect('changed', lambda _: self._write_value())

    def _write_value(self):
        t, v = self._step.get('type', 'key'), self._val.get_text()
        if   t == 'key':   self._step['combo'] = v
        elif t == 'text':  self._step['value'] = v
        elif t == 'shell': self._step['cmd']   = v
        elif t == 'delay':
            try: self._step['ms'] = int(v)
            except ValueError: pass


# ── App picker dialog ─────────────────────────────────────────────────────────

class AppPickerDialog(Adw.Dialog):
    """Search installed .desktop apps and pick one."""

    def __init__(self, parent, on_pick):
        super().__init__(title='Choose App', content_width=520)
        self._on_pick = on_pick
        self._apps    = []
        self._rows    = []

        tb = Adw.ToolbarView()
        header = Adw.HeaderBar()
        tb.add_top_bar(header)

        self._search = Gtk.SearchEntry(placeholder_text='Search applications…')
        self._search.set_margin_top(8); self._search.set_margin_bottom(8)
        self._search.set_margin_start(12); self._search.set_margin_end(12)
        self._search.connect('search-changed', self._filter)

        self._list = Gtk.ListBox()
        self._list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list.add_css_class('boxed-list')
        self._list.set_margin_start(12); self._list.set_margin_end(12)
        self._list.set_margin_bottom(12)

        self._spinner = Gtk.Spinner()
        self._spinner.set_spinning(True)
        self._spinner.set_margin_top(40)
        self._spinner.set_halign(Gtk.Align.CENTER)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_min_content_height(400)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._stack = Gtk.Stack()
        self._stack.add_named(self._spinner, 'loading')
        self._stack.add_named(self._list, 'list')
        self._stack.set_visible_child_name('loading')

        scroll.set_child(self._stack)

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.append(self._search)
        vbox.append(scroll)
        tb.set_content(vbox)
        self.set_child(tb)
        self.present(parent)

        threading.Thread(target=self._load_apps, daemon=True).start()

    def _load_apps(self):
        apps = get_installed_apps()
        GLib.idle_add(self._populate, apps)

    def _populate(self, apps):
        self._apps = apps
        self._stack.set_visible_child_name('list')
        self._build_rows(apps)

    def _build_rows(self, apps):
        while child := self._list.get_first_child():
            self._list.remove(child)
        for app in apps:
            row = Adw.ActionRow(title=app['name'], subtitle=app['exec'][:60])
            row.set_activatable(True)
            icon_path = _resolve_icon_path(app.get('icon'))
            if icon_path:
                try:
                    from PIL import Image as PILImg
                    pil = PILImg.open(icon_path).convert('RGBA')
                    pil.thumbnail((32, 32))
                    bg = PILImg.new('RGBA', (32, 32), (30, 30, 30, 255))
                    ox = (32 - pil.width) // 2
                    oy = (32 - pil.height) // 2
                    bg.paste(pil, (ox, oy), pil.split()[3] if pil.mode == 'RGBA' else None)
                    pb = pil_to_pixbuf(bg.convert('RGB'), 32)
                    img_widget = Gtk.Image.new_from_pixbuf(pb)
                    img_widget.set_pixel_size(32)
                    row.add_prefix(img_widget)
                except Exception:
                    pass
            exec_cmd = app['exec']
            row.connect('activated', lambda _, cmd=exec_cmd: self._pick(cmd))
            self._list.append(row)

    def _filter(self, entry):
        q = entry.get_text().lower()
        if not q:
            self._build_rows(self._apps)
        else:
            filtered = [a for a in self._apps if q in a['name'].lower() or q in a['exec'].lower()]
            self._build_rows(filtered)

    def _pick(self, cmd: str):
        self._on_pick(cmd)
        self.close()


# ── Icon library picker ───────────────────────────────────────────────────────

class IconPickerDialog(Adw.Dialog):
    def __init__(self, parent, on_pick):
        super().__init__(title='Icon Library', content_width=560)
        self._on_pick = on_pick

        tb = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())

        search = Gtk.SearchEntry(placeholder_text='Search icons…')
        search.set_margin_top(8); search.set_margin_bottom(8)
        search.set_margin_start(12); search.set_margin_end(12)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_min_content_height(400)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self._flow = Gtk.FlowBox()
        self._flow.set_valign(Gtk.Align.START)
        self._flow.set_max_children_per_line(6)
        self._flow.set_selection_mode(Gtk.SelectionMode.NONE)
        self._flow.set_row_spacing(4); self._flow.set_column_spacing(4)
        self._flow.set_margin_top(8); self._flow.set_margin_bottom(8)
        self._flow.set_margin_start(8); self._flow.set_margin_end(8)

        scroll.set_child(self._flow)
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        vbox.append(search)
        vbox.append(scroll)
        tb.set_content(vbox)
        self.set_child(tb)

        self._icons = cfg.get_icon_library()
        self._populate(self._icons)
        search.connect('search-changed', lambda e: self._populate(
            [(l, p) for l, p in self._icons if e.get_text().lower() in l.lower()]
            if e.get_text() else self._icons))
        self.present(parent)

    def _populate(self, icons):
        while child := self._flow.get_child_at_index(0):
            self._flow.remove(child)
        for label, path in icons:
            btn = Gtk.Button()
            btn.add_css_class('flat')
            btn.set_tooltip_text(label)
            btn.set_size_request(72, 80)
            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            vbox.set_valign(Gtk.Align.CENTER)
            vbox.set_halign(Gtk.Align.CENTER)
            iw = Gtk.Image()
            iw.set_pixel_size(48)
            try:
                from PIL import Image as PILImg
                pil = PILImg.open(path).convert('RGBA')
                pil.thumbnail((48, 48))
                bg = PILImg.new('RGBA', (48, 48), (20, 20, 20, 255))
                ox, oy = (48 - pil.width) // 2, (48 - pil.height) // 2
                bg.paste(pil, (ox, oy), pil.split()[3] if pil.mode == 'RGBA' else None)
                iw.set_from_pixbuf(pil_to_pixbuf(bg.convert('RGB'), 48))
            except Exception:
                iw.set_from_icon_name('image-missing-symbolic')
            lbl = Gtk.Label(label=label[:10])
            lbl.add_css_class('caption')
            lbl.set_ellipsize(3)
            vbox.append(iw)
            vbox.append(lbl)
            btn.set_child(vbox)
            btn.connect('clicked', lambda _, p=path: self._pick(p))
            self._flow.append(btn)

    def _pick(self, path):
        self._on_pick(path)
        self.close()


# ── Event monitor dialog ──────────────────────────────────────────────────────

class EventMonitorDialog(Adw.Dialog):
    """Shows raw USB events so unknown buttons can be identified."""

    def __init__(self, parent):
        super().__init__(title='Button Event Monitor', content_width=480)
        self._running = True
        self._device  = None

        tb = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(16); box.set_margin_bottom(16)
        box.set_margin_start(16); box.set_margin_end(16)

        info = Gtk.Label(label='Press any button on the device to see its code.\n'
                                'Use these codes in custom button mappings.')
        info.set_wrap(True)
        info.add_css_class('dim-label')
        box.append(info)

        self._status = Gtk.Label(label='Connecting to device…')
        self._status.add_css_class('caption')
        box.append(self._status)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_min_content_height(240)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._log = Gtk.TextView()
        self._log.set_editable(False)
        self._log.set_monospace(True)
        self._log.add_css_class('card')
        scroll.set_child(self._log)
        box.append(scroll)

        clear_btn = Gtk.Button(label='Clear')
        clear_btn.add_css_class('flat')
        clear_btn.connect('clicked', lambda _: self._log.get_buffer().set_text(''))
        box.append(clear_btn)

        tb.set_content(box)
        self.set_child(tb)
        self.connect('closed', self._on_closed)
        self.present(parent)

        threading.Thread(target=self._monitor, daemon=True).start()

    def _monitor(self):
        from .device import Device
        dev = Device()
        try:
            dev.open()
            GLib.idle_add(self._status.set_text, 'Connected — press any button')
            self._device = dev
            while self._running:
                ev = dev.read_event(timeout_ms=300)
                if ev is None:
                    continue
                code, state = ev.get('code', 0), ev.get('state', 0)
                if state == 0:
                    continue
                name = self._guess_name(code)
                msg  = f'code=0x{code:02x} ({code:3d})  state={state}  {name}\n'
                GLib.idle_add(self._append, msg)
        except Exception as e:
            GLib.idle_add(self._status.set_text, f'Error: {e}')
        finally:
            try:
                dev.disconnect()
            except Exception:
                pass

    def _guess_name(self, code: int) -> str:
        names = {
            **{i: f'LCD button {i}' for i in range(1, 7)},
            0x25: 'Physical LEFT',
            0x30: 'Physical CENTER',
            0x31: 'Physical RIGHT',
        }
        return names.get(code, '← unknown / knob?')

    def _append(self, text: str):
        buf = self._log.get_buffer()
        buf.insert(buf.get_end_iter(), text)
        # auto-scroll
        self._log.scroll_to_iter(buf.get_end_iter(), 0, False, 0, 0)

    def _on_closed(self, *_):
        self._running = False


# ── Button editor dialog ──────────────────────────────────────────────────────

class ButtonEditor(Adw.Dialog):
    def __init__(self, parent, btn_cfg: dict, on_save, title='Edit Button'):
        super().__init__(title=title, content_width=520)
        self._data       = copy.deepcopy(btn_cfg)
        self._on_save    = on_save
        self._macro_rows = []
        self._parent     = parent

        toolbar = Adw.ToolbarView()
        header  = Adw.HeaderBar()
        save_btn = Gtk.Button(label='Save')
        save_btn.add_css_class('suggested-action')
        save_btn.connect('clicked', self._save)
        header.pack_end(save_btn)
        toolbar.add_top_bar(header)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(500)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        content.set_margin_top(16); content.set_margin_bottom(16)
        content.set_margin_start(16); content.set_margin_end(16)

        # ── Appearance ──
        appear_group = Adw.PreferencesGroup(title='Appearance')

        self._preview = Gtk.Image()
        self._preview.set_pixel_size(88)
        prev_row = Adw.ActionRow(title='Preview')
        prev_row.add_suffix(self._preview)
        appear_group.add(prev_row)

        img_model = Gtk.StringList.new(['Image File', 'Text Label', 'Solid Color'])
        self._img_type = Adw.ComboRow(title='Image Type')
        self._img_type.set_model(img_model)
        self._img_type.set_selected({'file': 0, 'text': 1, 'color': 2}.get(
            self._data['image'].get('type', 'color'), 2))
        self._img_type.connect('notify::selected', self._on_img_type)
        appear_group.add(self._img_type)

        # File row
        self._file_row = Adw.ActionRow(title='Image File')
        self._file_label = Gtk.Label(
            label=os.path.basename(self._data['image'].get('path', '')) or 'None',
            ellipsize=3, max_width_chars=18)
        fbox = Gtk.Box(spacing=6)
        fbox.set_valign(Gtk.Align.CENTER)
        browse_btn = Gtk.Button(label='Browse…')
        browse_btn.add_css_class('flat')
        browse_btn.connect('clicked', lambda _: self._pick_file())
        lib_btn = Gtk.Button(label='Library…')
        lib_btn.add_css_class('flat')
        lib_btn.connect('clicked', lambda _: IconPickerDialog(self._parent, self._set_image_path))
        fbox.append(self._file_label)
        fbox.append(browse_btn)
        fbox.append(lib_btn)
        self._file_row.add_suffix(fbox)
        appear_group.add(self._file_row)

        self._text_row = Adw.EntryRow(title='Label Text')
        self._text_row.set_text(self._data['image'].get('text', ''))
        self._text_row.connect('changed', lambda _: self._refresh_preview())
        appear_group.add(self._text_row)

        bg_row = Adw.ActionRow(title='Background Color')
        self._bg_btn = Gtk.ColorButton()
        self._bg_btn.set_rgba(hex_to_gdk(self._data['image'].get('bg', '#141414')))
        self._bg_btn.set_valign(Gtk.Align.CENTER)
        self._bg_btn.connect('color-set', lambda _: self._refresh_preview())
        bg_row.add_suffix(self._bg_btn)
        appear_group.add(bg_row)

        fg_row = Adw.ActionRow(title='Text Color')
        self._fg_btn = Gtk.ColorButton()
        self._fg_btn.set_rgba(hex_to_gdk(self._data['image'].get('fg', '#ffffff')))
        self._fg_btn.set_valign(Gtk.Align.CENTER)
        self._fg_btn.connect('color-set', lambda _: self._refresh_preview())
        fg_row.add_suffix(self._fg_btn)
        self._fg_row = fg_row
        appear_group.add(fg_row)
        content.append(appear_group)

        # ── Action ──
        action_group = Adw.PreferencesGroup(title='Action')

        action_types = Gtk.StringList.new([lbl for _, lbl in cfg.ACTION_TYPES])
        self._action_type = Adw.ComboRow(title='Type')
        self._action_type.set_model(action_types)
        act_keys = [k for k, _ in cfg.ACTION_TYPES]
        cur_act  = self._data.get('action', {}).get('type', 'none')
        self._action_type.set_selected(act_keys.index(cur_act) if cur_act in act_keys else 0)
        self._action_type.connect('notify::selected', self._on_action_type)
        action_group.add(self._action_type)

        # Command row with app picker button
        self._cmd_row = Adw.ActionRow(title='Command')
        cmd_box = Gtk.Box(spacing=6)
        cmd_box.set_valign(Gtk.Align.CENTER)
        self._cmd_entry = Gtk.Entry()
        self._cmd_entry.set_hexpand(True)
        self._cmd_entry.set_text(self._data.get('action', {}).get('cmd', ''))
        self._cmd_entry.set_placeholder_text('/usr/bin/app or flatpak run …')
        pick_btn = Gtk.Button(icon_name='application-x-executable-symbolic')
        pick_btn.add_css_class('flat')
        pick_btn.set_tooltip_text('Browse installed apps')
        pick_btn.connect('clicked', lambda _: AppPickerDialog(
            self._parent, lambda cmd: self._cmd_entry.set_text(cmd)))
        cmd_box.append(self._cmd_entry)
        cmd_box.append(pick_btn)
        self._cmd_row.add_suffix(cmd_box)
        action_group.add(self._cmd_row)

        media_model = Gtk.StringList.new([lbl for _, lbl in cfg.MEDIA_CMDS])
        self._media_row = Adw.ComboRow(title='Media Action')
        self._media_row.set_model(media_model)
        media_keys = [k for k, _ in cfg.MEDIA_CMDS]
        cur_media  = self._data.get('action', {}).get('cmd', 'PlayPause')
        self._media_row.set_selected(
            media_keys.index(cur_media) if cur_media in media_keys else 0)
        action_group.add(self._media_row)

        sys_model = Gtk.StringList.new([lbl for _, lbl in cfg.SYSTEM_CMDS])
        self._sys_row = Adw.ComboRow(title='System Action')
        self._sys_row.set_model(sys_model)
        sys_keys  = [k for k, _ in cfg.SYSTEM_CMDS]
        cur_sys   = self._data.get('action', {}).get('cmd', 'lock')
        self._sys_row.set_selected(sys_keys.index(cur_sys) if cur_sys in sys_keys else 0)
        action_group.add(self._sys_row)

        self._page_delta_row = Adw.ActionRow(title='Direction')
        delta_model = Gtk.StringList.new(['Previous Page', 'Next Page'])
        self._page_delta = Gtk.DropDown(model=delta_model)
        self._page_delta.set_valign(Gtk.Align.CENTER)
        self._page_delta.set_selected(0 if self._data.get('action', {}).get('delta', 1) == -1 else 1)
        self._page_delta_row.add_suffix(self._page_delta)
        action_group.add(self._page_delta_row)
        content.append(action_group)

        # ── Macro ──
        self._macro_group = Adw.PreferencesGroup(title='Macro Steps')
        self._macro_list  = Gtk.ListBox()
        self._macro_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._macro_list.add_css_class('boxed-list')
        self._macro_group.add(self._macro_list)

        add_dd  = Gtk.DropDown(model=Gtk.StringList.new(
            [lbl for _, lbl in cfg.MACRO_STEP_TYPES]), halign=Gtk.Align.START)
        self._add_step_dd = add_dd
        add_btn = Gtk.Button(label='Add Step', halign=Gtk.Align.START)
        add_btn.add_css_class('pill')
        add_btn.connect('clicked', self._add_macro_step)
        sbox = Gtk.Box(spacing=8)
        sbox.append(add_dd); sbox.append(add_btn)
        self._macro_group.add(sbox)
        content.append(self._macro_group)

        scroll.set_child(content)
        toolbar.set_content(scroll)
        self.set_child(toolbar)

        for step in self._data.get('action', {}).get('steps', []):
            self._add_step_row(copy.deepcopy(step))

        self._update_visibility()
        self._refresh_preview()
        self.present(parent)

    def _refresh_preview(self):
        self._sync_image_data()
        self._preview.set_from_pixbuf(pil_to_pixbuf(render_button_image(self._data), 88))

    def _sync_image_data(self):
        self._data['image']['type'] = {0: 'file', 1: 'text', 2: 'color'}[self._img_type.get_selected()]
        self._data['image']['text'] = self._text_row.get_text()
        self._data['image']['bg']   = gdk_to_hex(self._bg_btn.get_rgba())
        self._data['image']['fg']   = gdk_to_hex(self._fg_btn.get_rgba())

    def _on_img_type(self, *_):
        self._update_visibility(); self._refresh_preview()

    def _update_visibility(self):
        t   = self._img_type.get_selected()
        act = [k for k, _ in cfg.ACTION_TYPES][self._action_type.get_selected()]
        self._file_row.set_visible(t == 0)
        self._text_row.set_visible(t == 1)
        self._fg_row.set_visible(t == 1)
        self._cmd_row.set_visible(act in ('launch', 'shell'))
        self._media_row.set_visible(act == 'media')
        self._sys_row.set_visible(act == 'system')
        self._page_delta_row.set_visible(act == 'page')
        self._macro_group.set_visible(act == 'macro')
        self._cmd_row.set_title('App Command' if act == 'launch' else 'Shell Command')

    def _on_action_type(self, *_):
        self._update_visibility()

    def _pick_file(self):
        dialog = Gtk.FileDialog(title='Choose Image')
        filt = Gtk.FileFilter()
        filt.set_name('Images')
        for mime in ('image/png', 'image/jpeg', 'image/svg+xml', 'image/gif'):
            filt.add_mime_type(mime)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(filt)
        dialog.set_filters(store)
        dialog.open(self._parent, None, self._on_file_chosen)

    def _on_file_chosen(self, dialog, result):
        try:
            f = dialog.open_finish(result)
            if f:
                self._set_image_path(f.get_path())
        except Exception:
            pass

    def _set_image_path(self, path: str):
        self._data['image']['path'] = path
        self._file_label.set_text(os.path.basename(path))
        self._img_type.set_selected(0)
        self._update_visibility()
        self._refresh_preview()

    def _add_step_row(self, step: dict):
        row = MacroStepRow(step, self._remove_step_row)
        self._macro_list.append(row)
        self._macro_rows.append((row, step))

    def _add_macro_step(self, *_):
        keys  = [k for k, _ in cfg.MACRO_STEP_TYPES]
        stype = keys[self._add_step_dd.get_selected()]
        step  = {'type': stype, 'combo': '', 'value': '', 'cmd': '', 'ms': 100}
        self._add_step_row(step)

    def _remove_step_row(self, row):
        self._macro_rows = [(r, s) for r, s in self._macro_rows if r is not row]
        self._macro_list.remove(row)

    def _save(self, *_):
        self._sync_image_data()
        act_keys = [k for k, _ in cfg.ACTION_TYPES]
        act_type = act_keys[self._action_type.get_selected()]
        action   = {'type': act_type}
        if act_type in ('launch', 'shell'):
            action['cmd'] = self._cmd_entry.get_text()
        elif act_type == 'media':
            action['cmd'] = [k for k, _ in cfg.MEDIA_CMDS][self._media_row.get_selected()]
        elif act_type == 'system':
            action['cmd'] = [k for k, _ in cfg.SYSTEM_CMDS][self._sys_row.get_selected()]
        elif act_type == 'page':
            action['delta'] = -1 if self._page_delta.get_selected() == 0 else 1
        elif act_type == 'macro':
            action['steps'] = [s for _, s in self._macro_rows]
        self._data['action'] = action
        self._on_save(self._data)
        self.close()


# ── Preset loader ─────────────────────────────────────────────────────────────

class PresetDialog(Adw.Dialog):
    def __init__(self, parent, on_load):
        super().__init__(title='Load Preset', content_width=360)
        self._on_load = on_load
        tb = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())
        group = Adw.PreferencesGroup(title='Load a preset into the current page')
        group.set_margin_top(16); group.set_margin_bottom(16)
        group.set_margin_start(16); group.set_margin_end(16)
        descs = {
            'Apps':  'Chrome · Terminal · Telegram · Settings · Screenshot · Lock',
            'Media': 'Prev · Play/Pause · Next · Vol↓ · Mute · Vol↑',
            'Blank': 'Clear all 6 buttons',
        }
        for name, factory in cfg.PRESETS.items():
            row = Adw.ActionRow(title=name, subtitle=descs.get(name, ''))
            btn = Gtk.Button(label='Load')
            btn.add_css_class('flat')
            btn.set_valign(Gtk.Align.CENTER)
            btn.connect('clicked', lambda _, f=factory: (self._on_load(f()), self.close()))
            row.add_suffix(btn)
            group.add(row)
        tb.set_content(group)
        self.set_child(tb)
        self.present(parent)


# ── Rename page dialog ────────────────────────────────────────────────────────

class RenameDialog(Adw.Dialog):
    def __init__(self, parent, current_name: str, on_rename):
        super().__init__(title='Rename Page', content_width=360)
        tb = Adw.ToolbarView()
        header = Adw.HeaderBar()
        ok_btn = Gtk.Button(label='Rename')
        ok_btn.add_css_class('suggested-action')
        header.pack_end(ok_btn)
        tb.add_top_bar(header)
        group = Adw.PreferencesGroup()
        group.set_margin_top(16); group.set_margin_bottom(16)
        group.set_margin_start(16); group.set_margin_end(16)
        self._entry = Adw.EntryRow(title='Page Name')
        self._entry.set_text(current_name)
        group.add(self._entry)
        tb.set_content(group)
        self.set_child(tb)
        def do_rename(*_):
            name = self._entry.get_text().strip()
            if name: on_rename(name)
            self.close()
        ok_btn.connect('clicked', do_rename)
        self._entry.connect('apply', do_rename)
        self.present(parent)


# ── Main window ───────────────────────────────────────────────────────────────

class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title='Soomfon Controller')
        self.set_default_size(920, 600)
        self._config      = cfg.load()
        self._page        = 0
        self._cards       = []
        self._phys_labels = {}
        self._build_ui()
        GLib.timeout_add_seconds(3, self._poll_daemon_status)
        GLib.idle_add(self._poll_daemon_status)

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        toolbar = Adw.ToolbarView()
        header  = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle(title='Soomfon', subtitle='Stream Controller SE'))

        # Preset button
        preset_btn = Gtk.Button(icon_name='document-open-symbolic')
        preset_btn.add_css_class('flat')
        preset_btn.set_tooltip_text('Load Preset into Current Page')
        preset_btn.connect('clicked', self._load_preset)
        header.pack_start(preset_btn)

        # Monitor button
        mon_btn = Gtk.Button(icon_name='media-record-symbolic')
        mon_btn.add_css_class('flat')
        mon_btn.set_tooltip_text('Event Monitor — discover button codes')
        mon_btn.connect('clicked', lambda _: EventMonitorDialog(self))
        header.pack_start(mon_btn)

        # Brightness
        bri_btn = Gtk.Button(icon_name='display-brightness-symbolic')
        bri_btn.add_css_class('flat')
        bri_btn.set_tooltip_text('Brightness')
        bri_btn.connect('clicked', self._show_brightness)
        header.pack_end(bri_btn)

        toolbar.add_top_bar(header)

        # Status / daemon banner
        self._status_bar = self._build_status_bar()
        toolbar.add_bottom_bar(self._status_bar)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(210)
        paned.set_start_child(self._build_sidebar())
        paned.set_end_child(self._build_content())
        toolbar.set_content(paned)
        self.set_content(toolbar)
        self._rebuild_page_list()

    def _build_status_bar(self):
        box = Gtk.Box(spacing=10)
        box.set_margin_start(12); box.set_margin_end(12)
        box.set_margin_top(4); box.set_margin_bottom(4)

        self._daemon_dot = Gtk.Label(label='●')
        self._daemon_dot.add_css_class('caption')
        box.append(self._daemon_dot)

        self._daemon_label = Gtk.Label(label='Checking daemon…', xalign=0)
        self._daemon_label.add_css_class('caption')
        self._daemon_label.add_css_class('dim-label')
        self._daemon_label.set_hexpand(True)
        box.append(self._daemon_label)

        self._daemon_btn = Gtk.Button()
        self._daemon_btn.add_css_class('flat')
        self._daemon_btn.add_css_class('pill')
        self._daemon_btn.connect('clicked', self._toggle_daemon)
        box.append(self._daemon_btn)

        return box

    def _build_sidebar(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_size_request(210, -1)
        box.add_css_class('background')

        lbl = Gtk.Label(label='PAGES', xalign=0)
        lbl.add_css_class('heading')
        lbl.set_margin_top(14); lbl.set_margin_start(14); lbl.set_margin_bottom(6)
        box.append(lbl)

        scroll = Gtk.ScrolledWindow(vexpand=True)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._page_list = Gtk.ListBox()
        self._page_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._page_list.add_css_class('navigation-sidebar')
        self._page_list.connect('row-selected', self._on_page_selected)
        scroll.set_child(self._page_list)
        box.append(scroll)

        sep = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
        sep.set_margin_top(4); sep.set_margin_bottom(4)
        box.append(sep)

        btn_row = Gtk.Box(spacing=4)
        btn_row.set_margin_start(8); btn_row.set_margin_end(8); btn_row.set_margin_bottom(8)
        for icon, tip, cb in [
            ('list-add-symbolic',      'Add Page',    self._add_page),
            ('document-edit-symbolic', 'Rename Page', self._rename_page),
            ('user-trash-symbolic',    'Delete Page', self._delete_page),
        ]:
            b = Gtk.Button(icon_name=icon)
            b.add_css_class('flat')
            b.set_tooltip_text(tip)
            b.set_hexpand(True)
            b.connect('clicked', cb)
            if icon == 'user-trash-symbolic':
                b.add_css_class('destructive-action')
            btn_row.append(b)
        box.append(btn_row)
        return box

    def _build_content(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        box.set_margin_top(24); box.set_margin_bottom(24)
        box.set_margin_start(24); box.set_margin_end(24)

        lbl = Gtk.Label(label='LCD BUTTONS', xalign=0)
        lbl.add_css_class('heading')
        box.append(lbl)

        self._grid = Gtk.Grid()
        self._grid.set_row_spacing(12); self._grid.set_column_spacing(12)
        self._cards = []
        for i in range(6):
            card = ButtonCard(i, self._edit_button)
            self._grid.attach(card, i % 3, i // 3, 1, 1)
            self._cards.append(card)
        box.append(self._grid)

        plbl = Gtk.Label(label='PHYSICAL BUTTONS', xalign=0)
        plbl.add_css_class('heading')
        box.append(plbl)

        phys_box = Gtk.Box(spacing=12)
        phys_box.set_homogeneous(True)
        for key, label in [('left', '◀ Left'), ('center', 'Center'), ('right', 'Right ▶')]:
            frame = Gtk.Frame()
            frame.add_css_class('card')
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            inner.set_margin_top(10); inner.set_margin_bottom(10)
            inner.set_margin_start(10); inner.set_margin_end(10)
            lbl2 = Gtk.Label(label=label)
            lbl2.add_css_class('caption-heading')
            inner.append(lbl2)
            act_lbl = Gtk.Label()
            act_lbl.add_css_class('caption')
            act_lbl.add_css_class('dim-label')
            act_lbl.set_text(cfg.action_label(
                self._config.get('physical', {}).get(key, {})))
            act_lbl.set_wrap(True)
            act_lbl.set_max_width_chars(16)
            inner.append(act_lbl)
            self._phys_labels[key] = act_lbl
            edit_btn = Gtk.Button(label='Edit')
            edit_btn.add_css_class('pill')
            edit_btn.connect('clicked', lambda _, k=key: self._edit_physical(k))
            inner.append(edit_btn)
            frame.set_child(inner)
            phys_box.append(frame)
        box.append(phys_box)

        note = Gtk.Label(label='Knob buttons and other controls: use the Event Monitor\n'
                                '(⏺ button in the toolbar) to discover their codes.')
        note.add_css_class('caption')
        note.add_css_class('dim-label')
        note.set_wrap(True)
        box.append(note)

        return box

    # ── Daemon status ─────────────────────────────────────────────────────────

    def _poll_daemon_status(self):
        running = dmn.is_running()
        if running:
            self._daemon_dot.remove_css_class('error')
            self._daemon_dot.add_css_class('success')
            self._daemon_label.set_text('Background daemon is running — device stays active when window is closed')
            self._daemon_btn.set_label('Stop')
        else:
            self._daemon_dot.remove_css_class('success')
            self._daemon_dot.add_css_class('error')
            self._daemon_label.set_text('Daemon not running — device will go blank when window is closed')
            self._daemon_btn.set_label('Start')
        return True  # keep timer alive

    def _toggle_daemon(self, *_):
        if dmn.is_running():
            dmn.stop()
        else:
            subprocess.Popen(
                ['python3', '-m', 'soomfon', '--daemon'],
                cwd='/home/shiel',
                stdout=open('/tmp/soomfon-daemon.log', 'w'),
                stderr=subprocess.STDOUT,
            )
        GLib.timeout_add(1500, self._poll_daemon_status)

    # ── Page list ─────────────────────────────────────────────────────────────

    def _rebuild_page_list(self):
        while child := self._page_list.get_row_at_index(0):
            self._page_list.remove(child)
        for page in self._config['pages']:
            row = Adw.ActionRow(title=page['name'])
            row.set_activatable(True)
            self._page_list.append(row)
        self._page_list.select_row(self._page_list.get_row_at_index(self._page))

    def _on_page_selected(self, lb, row):
        if row is None:
            return
        self._page = row.get_index()
        self._refresh_cards()

    def _refresh_cards(self):
        btns = self._config['pages'][self._page]['buttons']
        for i, card in enumerate(self._cards):
            card.update(btns[i])

    def _add_page(self, *_):
        idx = cfg.add_page(self._config)
        self._rebuild_page_list()
        self._page = idx
        self._page_list.select_row(self._page_list.get_row_at_index(idx))
        self._refresh_cards()
        cfg.save(self._config)

    def _rename_page(self, *_):
        current = self._config['pages'][self._page]['name']
        def do_rename(name):
            self._config['pages'][self._page]['name'] = name
            self._rebuild_page_list()
            cfg.save(self._config)
        RenameDialog(self, current, do_rename)

    def _delete_page(self, *_):
        if cfg.page_count(self._config) <= 1:
            return
        cfg.remove_page(self._config, self._page)
        self._page = max(0, self._page - 1)
        self._rebuild_page_list()
        self._refresh_cards()
        cfg.save(self._config)

    def _load_preset(self, *_):
        def on_load(page_data):
            self._config['pages'][self._page] = copy.deepcopy(page_data)
            cfg.save(self._config)
            self._rebuild_page_list()
            self._refresh_cards()
        PresetDialog(self, on_load)

    # ── Button editing ────────────────────────────────────────────────────────

    def _edit_button(self, idx: int):
        btn_cfg = cfg.get_button(self._config, self._page, idx)
        def on_save(new_cfg):
            cfg.set_button(self._config, self._page, idx, new_cfg)
            cfg.save(self._config)
            self._cards[idx].update(new_cfg)
        ButtonEditor(self, btn_cfg, on_save)

    def _edit_physical(self, key: str):
        phys_cfg = {
            'image':  {'type': 'color', 'bg': '#141414', 'fg': '#ffffff', 'text': '', 'path': ''},
            'action': self._config.get('physical', {}).get(key, {'type': 'none'}),
        }
        def on_save(new_cfg):
            self._config.setdefault('physical', {})[key] = new_cfg['action']
            cfg.save(self._config)
            self._phys_labels[key].set_text(cfg.action_label(new_cfg['action']))
        ButtonEditor(self, phys_cfg, on_save, title=f'Edit: {key.title()} Button')

    # ── Brightness ────────────────────────────────────────────────────────────

    def _show_brightness(self, *_):
        dialog = Adw.Dialog(title='Brightness', content_width=300)
        tb  = Adw.ToolbarView()
        tb.add_top_bar(Adw.HeaderBar())
        group = Adw.PreferencesGroup()
        group.set_margin_top(16); group.set_margin_bottom(16)
        group.set_margin_start(16); group.set_margin_end(16)
        row = Adw.ActionRow(title='Screen Brightness')
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        scale.set_hexpand(True)
        scale.set_value(self._config.get('brightness', 80))
        scale.set_draw_value(True)
        scale.set_valign(Gtk.Align.CENTER)
        def on_change(s):
            self._config['brightness'] = int(s.get_value())
            cfg.save(self._config)
        scale.connect('value-changed', on_change)
        row.add_suffix(scale)
        group.add(row)
        tb.set_content(group)
        dialog.set_child(tb)
        dialog.present(self)

    def do_close_request(self):
        # Don't clear the device — daemon keeps it alive
        return False


# ── Application ───────────────────────────────────────────────────────────────

class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id='com.soomfon.controller')

    def do_activate(self):
        MainWindow(self).present()


def main():
    App().run()
