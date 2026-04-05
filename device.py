"""USB protocol for Soomfon Stream Controller SE (VID=1500, PID=3001)."""

import io, struct, time, threading
import usb.core, usb.util
import gi
gi.require_version('Rsvg', '2.0')
from gi.repository import Rsvg
import cairo
from PIL import Image, ImageDraw, ImageFont

VID, PID   = 0x1500, 0x3001
IFACE      = 0
EP_OUT     = 0x03
EP_IN      = 0x82
PKT        = 1024
IN_PKT     = 512
IMG_SIZE   = 64


# ── Protocol ──────────────────────────────────────────────────────────────────

def _crt(cmd: str, *args: int) -> bytes:
    buf = bytearray(PKT)
    buf[0:3] = b'CRT'
    buf[5:5 + len(cmd)] = cmd.encode()
    off = 5 + len(cmd) + 2
    for i, a in enumerate(args):
        buf[off + i] = a
    return bytes(buf)


# ── Image rendering ───────────────────────────────────────────────────────────

def render_file(path: str, bg: tuple) -> Image.Image:
    icon = Image.open(path).convert('RGBA').resize(
        (IMG_SIZE - 8, IMG_SIZE - 8), Image.LANCZOS)
    out = Image.new('RGB', (IMG_SIZE, IMG_SIZE), bg)
    out.paste(icon, (4, 4), mask=icon.split()[3])
    return out


def render_svg(path: str, bg: tuple = (20, 20, 20), pad: int = 10) -> Image.Image:
    handle = Rsvg.Handle.new_from_file(path)
    handle.set_stylesheet(b'* { color: white; fill: white; }')
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, IMG_SIZE, IMG_SIZE)
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*[c / 255 for c in bg])
    ctx.paint()
    vp = Rsvg.Rectangle()
    vp.x = vp.y = pad
    vp.width = vp.height = IMG_SIZE - 2 * pad
    handle.render_document(ctx, vp)
    return Image.frombuffer(
        'RGBA', (IMG_SIZE, IMG_SIZE),
        bytes(surface.get_data()), 'raw', 'BGRA', 0, 1
    ).convert('RGB')


def render_text(text: str, bg: tuple, fg: tuple) -> Image.Image:
    img = Image.new('RGB', (IMG_SIZE, IMG_SIZE), bg)
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(
            '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf', 13)
    except Exception:
        font = ImageFont.load_default()
    words = text.split() or ['']
    lines, cur = [], ''
    for w in words:
        test = (cur + ' ' + w).strip()
        if draw.textbbox((0, 0), test, font=font)[2] <= IMG_SIZE - 8 and cur:
            cur = test
        elif not cur:
            cur = w
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    total = sum(draw.textbbox((0, 0), l, font=font)[3]
                for l in lines) + 3 * max(0, len(lines) - 1)
    y = (IMG_SIZE - total) // 2
    for l in lines:
        bb = draw.textbbox((0, 0), l, font=font)
        draw.text(((IMG_SIZE - (bb[2] - bb[0])) // 2, y), l, font=font, fill=fg)
        y += bb[3] - bb[1] + 3
    return img


def render_color(bg: tuple) -> Image.Image:
    return Image.new('RGB', (IMG_SIZE, IMG_SIZE), bg)


def to_jpeg(img: Image.Image) -> bytes:
    img = img.convert('RGB').resize((IMG_SIZE, IMG_SIZE), Image.LANCZOS).rotate(-90)
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=100)
    return buf.getvalue()


def hex_to_rgb(h: str) -> tuple:
    h = h.lstrip('#')
    return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))


# ── Device ────────────────────────────────────────────────────────────────────

class Device:
    def __init__(self):
        self._dev  = None
        self._lock = threading.Lock()

    def open(self):
        dev = usb.core.find(idVendor=VID, idProduct=PID)
        if dev is None:
            raise FileNotFoundError('Soomfon device not found')
        if dev.is_kernel_driver_active(IFACE):
            dev.detach_kernel_driver(IFACE)
        usb.util.claim_interface(dev, IFACE)
        self._dev = dev

    def close(self):
        if not self._dev:
            return
        try:
            self._write(_crt('CLE', 0x00, 0xFF))
            self._write(_crt('STP'))
            usb.util.release_interface(self._dev, IFACE)
            self._dev.attach_kernel_driver(IFACE)
        except Exception:
            pass
        self._dev = None

    def disconnect(self):
        """Release USB interface without clearing button images."""
        if not self._dev:
            return
        try:
            usb.util.release_interface(self._dev, IFACE)
            self._dev.attach_kernel_driver(IFACE)
        except Exception:
            pass
        self._dev = None

    @property
    def connected(self) -> bool:
        return self._dev is not None

    def _write(self, data: bytes):
        with self._lock:
            self._dev.write(EP_OUT, data, timeout=2000)
            time.sleep(0.001)

    def init(self):
        self._write(_crt('DIS'));      time.sleep(0.05)
        self._write(_crt('CONNECT')); time.sleep(0.05)
        self._write(_crt('LIG', 80)); time.sleep(0.05)
        self._write(_crt('CLE', 0x00, 0xFF))
        self._write(_crt('STP'));     time.sleep(0.1)

    def keepalive(self):
        self._write(_crt('CONNECT'))

    def set_brightness(self, pct: int):
        self._write(_crt('LIG', max(0, min(100, pct))))

    def set_image(self, button: int, img: Image.Image):
        jpeg = to_jpeg(img)
        bat  = bytearray(PKT)
        bat[0:3] = b'CRT'; bat[5:8] = b'BAT'
        bat[10]  = (len(jpeg) >> 8) & 0xFF
        bat[11]  = len(jpeg) & 0xFF
        bat[12]  = button
        self._write(bytes(bat))
        for i in range(0, len(jpeg), PKT):
            chunk = bytearray(PKT)
            piece = jpeg[i:i + PKT]
            chunk[:len(piece)] = piece
            self._write(bytes(chunk))
        self._write(_crt('STP'))

    def clear(self, button: int | None = None):
        idx = 0xFF if button is None else button
        self._write(_crt('CLE', 0x00, idx))
        self._write(_crt('STP'))

    def read_event(self, timeout_ms: int = 500) -> dict | None:
        try:
            data = self._dev.read(EP_IN, IN_PKT, timeout=timeout_ms)
        except usb.core.USBTimeoutError:
            return None
        except Exception:
            return None
        if len(data) <= 9 or all(b == 0 for b in data):
            return None
        return {'code': data[9], 'state': data[10] if len(data) > 10 else 1}
