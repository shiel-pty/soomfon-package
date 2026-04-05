"""Background daemon — keeps Soomfon device active regardless of GUI state."""

import os, time, signal, threading
from pathlib import Path

from .device import Device
from .config import load, CONFIG_PATH, render_button_image, page_count, get_button
from . import executor

PID_FILE = Path('/tmp/soomfon-daemon.pid')


class Daemon:
    def __init__(self):
        self._device  = Device()
        self._config  = {}
        self._page    = 0
        self._running = False
        self._mtime   = 0
        self._lock    = threading.Lock()

    def run(self):
        self._running = True
        PID_FILE.write_text(str(os.getpid()))
        print(f'[soomfon] daemon started (PID {os.getpid()})', flush=True)

        while self._running:
            if not self._device.connected:
                self._try_connect()
                if not self._device.connected:
                    time.sleep(5)
                    continue
            self._check_reload()
            time.sleep(1)

        self._cleanup()

    def _try_connect(self):
        try:
            self._device.open()
            self._device.init()
            with self._lock:
                self._config = load()
                self._mtime  = self._config_mtime()
            self._apply_page()
            threading.Thread(target=self._event_loop,     daemon=True).start()
            threading.Thread(target=self._keepalive_loop, daemon=True).start()
            print('[soomfon] device connected', flush=True)
        except Exception as e:
            print(f'[soomfon] connect failed: {e}', flush=True)

    def _config_mtime(self):
        try:
            return os.path.getmtime(CONFIG_PATH)
        except OSError:
            return 0

    def _check_reload(self):
        mt = self._config_mtime()
        if mt != self._mtime:
            self._mtime = mt
            with self._lock:
                self._config = load()
                n = page_count(self._config)
                self._page = max(0, min(self._page, n - 1))
            self._apply_page()
            print('[soomfon] config reloaded', flush=True)

    def _apply_page(self):
        if not self._device.connected:
            return
        try:
            with self._lock:
                btns = list(self._config['pages'][self._page]['buttons'])
                bri  = self._config.get('brightness', 80)
            self._device.set_brightness(bri)
            for i, btn in enumerate(btns):
                img = render_button_image(btn)
                self._device.set_image(i + 1, img)
        except Exception as e:
            print(f'[soomfon] apply error: {e}', flush=True)
            self._device._dev = None

    def _switch_page(self, new_idx: int):
        with self._lock:
            n = page_count(self._config)
            self._page = max(0, min(n - 1, new_idx))
        self._apply_page()

    def _event_loop(self):
        phys_map = {0x25: 'left', 0x30: 'center', 0x31: 'right'}
        while self._running and self._device.connected:
            ev = self._device.read_event()
            if ev is None or ev.get('state') == 0:
                continue
            code = ev['code']
            with self._lock:
                conf = self._config
                pg   = self._page
            if 0x01 <= code <= 0x06:
                btn    = get_button(conf, pg, code - 1)
                action = btn.get('action', {'type': 'none'})
                executor.execute(action, on_page_change=self._switch_page,
                                 current_page=pg, page_count=page_count(conf))
            elif code in phys_map:
                key    = phys_map[code]
                action = conf.get('physical', {}).get(key, {'type': 'none'})
                executor.execute(action, on_page_change=self._switch_page,
                                 current_page=pg, page_count=page_count(conf))
            else:
                print(f'[soomfon] unknown button: code=0x{code:02x} state={ev.get("state")}',
                      flush=True)

    def _keepalive_loop(self):
        while self._running and self._device.connected:
            time.sleep(4)
            try:
                self._device.keepalive()
            except Exception:
                self._device._dev = None

    def _cleanup(self):
        self._running = False
        try:
            self._device.close()
        except Exception:
            pass
        try:
            PID_FILE.unlink(missing_ok=True)
        except Exception:
            pass
        print('[soomfon] daemon stopped', flush=True)


# ── Public helpers ────────────────────────────────────────────────────────────

def is_running() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, ValueError, OSError):
        PID_FILE.unlink(missing_ok=True)
        return False


def stop():
    """Send SIGTERM to daemon if running."""
    if not PID_FILE.exists():
        return
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, signal.SIGTERM)
    except Exception:
        pass


def main():
    d = Daemon()
    signal.signal(signal.SIGTERM, lambda *_: setattr(d, '_running', False))
    signal.signal(signal.SIGINT,  lambda *_: setattr(d, '_running', False))
    d.run()
