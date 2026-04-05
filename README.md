# Soomfon Stream Controller

A Linux GTK4 GUI for the **Soomfon / Mirabox Stream Controller SE** — a USB macro pad with 6 LCD buttons, 3 physical side buttons, and 3 rotary knobs.

> Also works with other Mirabox-family devices (Ajazz, similar OEM pads) using VID=`0x1500` / PID=`0x3001`.

![screenshot placeholder](docs/screenshot.png)

## Features

- **Live LCD button images** — set any PNG/JPG/SVG icon or typed label per button
- **Multiple pages** — switch between pages from the device or GUI; each page is 6 independently configured buttons
- **Action types**: Launch App, Run Shell Command, Media Control (MPRIS + pactl), System Actions (lock, screenshot, logout), Switch Page, Macro (key combos, type text, delays, shell)
- **App picker** — browse all installed `.desktop` apps (system + Flatpak) to fill the command field
- **Icon library** — bundled Spotify-style media icons + system app icons
- **Background daemon** — device stays configured after closing the GUI window
- **Auto-reload** — daemon watches `~/.config/soomfon/config.json` and applies changes within ~1 second
- **Event Monitor** — discover the USB codes for any unrecognised button
- **Presets** — load built-in _Apps_ or _Media_ page layouts in one click
- **Brightness control**

## Requirements

- Linux with udev and systemd
- Python 3.10+
- GTK 4 + libadwaita
- python3-pyusb, python3-pil, python3-gi, python3-evdev
- gir1.2-rsvg-2.0 (SVG rendering)

## Installation (Debian / Ubuntu)

Download the latest `.deb` from [Releases](https://github.com/shiel-pty/soomfon-package/releases) and install:

```bash
sudo dpkg -i soomfon_*.deb
sudo apt-get install -f   # install any missing dependencies
```

Then plug in your device and launch **Soomfon** from the applications menu, or run:

```bash
soomfon
```

The background daemon starts automatically on login via systemd. You can also start/stop it from the status bar inside the app.

## Installation (from source)

```bash
# 1. Install system dependencies
sudo apt install python3-gi python3-pil gir1.2-gtk-4.0 gir1.2-adw-1 \
                 gir1.2-rsvg-2.0 python3-cairo

pip3 install --user pyusb evdev

# 2. Install udev rule (allows non-root USB access)
sudo cp packaging/99-soomfon.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules && sudo udevadm trigger
sudo usermod -aG plugdev $USER   # log out and back in

# 3. Run the GUI
cd ~
python3 -m soomfon

# 4. (Optional) Start the background daemon
python3 -m soomfon --daemon &

# 5. (Optional) Enable as a systemd user service
cp packaging/soomfon.service ~/.config/systemd/user/
systemctl --user enable --now soomfon
```

## USB Protocol

The device uses a vendor-specific USB protocol (not standard HID writes).  
Protocol details were reverse-engineered from:
- [ftl/strmctrl](https://github.com/ftl/strmctrl) (Go)
- [4ndv/mirajazz](https://github.com/4ndv/mirajazz) (Rust)

Key facts:
- Endpoints: OUT `0x03` (1024-byte packets), IN `0x82` (512-byte packets)
- Commands are zero-padded 1024-byte packets starting with `CRT`
- Button images: 64×64 JPEG, rotated −90° before sending

## Configuration

Config is stored at `~/.config/soomfon/config.json` and is human-readable JSON. The daemon hot-reloads it on any change.

## License

MIT — see [LICENSE](LICENSE)
