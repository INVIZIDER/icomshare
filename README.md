# SoundShare

SoundShare is a Tkinter desktop application for private rooms with one administrator and one guest. Audio is sent as raw PCM16 mono over WebSocket, without Opus, MP3, AAC, compression, browser processing, noise suppression, echo cancellation, or automatic gain control.

## Features

- Create or join a room with a six-character code.
- Administrator-only audio direction control:
  - Guest listens to administrator
  - Administrator listens to guest
  - Transmission off
- Select input and output devices independently on each side.
- Independent transmission and listening volume on each side.
- PCM16, 48 kHz, mono, 20 ms blocks.
- Native desktop Tkinter interface in English.
- IC-7300 USB CI-V CAT control for frequency, mode, and press-to-talk.
- Explicit administrator authorization is required before the guest can control the radio.
- Server and desktop PTT watchdogs stop a transmission after 15 seconds.

## Requirements

- Python 3.10+
- Tk 8.6+ (`python3-tk` on Debian/Ubuntu)
- PortAudio (`portaudio19-dev` on Debian/Ubuntu before installing Python packages)
- Node.js 20+ for the room relay server
- For radio control: Icom IC-7300 connected by USB with CI-V Transceive disabled or otherwise configured for stable CAT responses

## Install

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
npm install
```

## Run

Start the relay server in one terminal:

```bash
npm start
```

Start the desktop client in another terminal:

```bash
. .venv/bin/activate
python soundshare.py
```

The default server URL is `ws://localhost:3000/socket`. To use another computer or server, change the URL at the bottom of the welcome screen, or set `SOUNDSHARE_URL` before launching.

For Internet deployment, terminate TLS with an HTTPS/WSS reverse proxy. Room codes are temporary invitation capabilities, not authenticated accounts.

## Packaged applications

The Linux artifacts are created in `dist/`:

- `SoundShare-x86_64.AppImage` — portable Linux application
- `SoundShare` — self-contained Linux executable

Build the AppImage locally with:

```bash
.venv/bin/pip install -r requirements-dev.txt
packaging/build-appimage.sh
```

A native Windows `.exe` must be compiled on Windows because PyInstaller does not cross-compile native Windows binaries from Linux. The workflow `.github/workflows/windows-build.yml` builds `SoundShare-Windows-x64/SoundShare.exe` when run through **Actions → Build Windows client → Run workflow**. Upload that artifact instead of moving the Linux executable to Windows.

To build locally on Windows with Python 3.12 installed:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1
```

The result is `dist\SoundShare.exe`.

## Network and ports

Only the computer running the relay server accepts incoming connections. Guest and administrator clients normally need outbound access only.

- Same computer: `ws://localhost:3000/socket`
- LAN: find the server's private IPv4 address (for example `192.168.1.20`) and use `ws://192.168.1.20:3000/socket`
- Internet: expose a server, preferably through an HTTPS/WSS reverse proxy on TCP 443, and use `wss://your-domain.example/socket`

For direct Internet testing without a reverse proxy, forward **TCP 3000** on the router to the relay computer and permit TCP 3000 in that computer's firewall. This exposes an unencrypted `ws://` service and is not recommended for a public deployment. A public IP address alone is not enough; the forwarding and firewall rules must exist.

For production, forward only TCP 443 to an HTTPS reverse proxy, keep port 3000 bound to a private interface/firewall rule behind the proxy, and terminate TLS at the proxy. No UDP, TURN, or WebRTC port range is used. Clients do not need router port forwarding for audio or USB/radio control because both travel over the outbound WebSocket connection.

## IC-7300 remote control

1. Connect the IC-7300 USB cable to the administrator computer.
2. In SoundShare, create a room and select the IC-7300 USB CAT serial port. Do not select the USB audio device as the CAT port.
3. Choose the baud rate configured under the radio's SET > Connectors > CI-V settings. The application currently uses CI-V address `94h`.
4. Connect the CAT port, verify the displayed frequency, then enable **Allow the connected guest to tune and transmit** if appropriate.
5. Use **Hold to transmit** only while monitoring the radio and its audio path. Releasing the button sends PTT off immediately, and a 15-second watchdog provides a secondary stop.

Before enabling guest control, the administrator can set an allowed frequency range and select the modulation modes the guest may use. These limits are enforced both in the guest interface and again by the relay server. Administrator commands are not restricted by the guest policy.

The CAT implementation supports frequency, USB/LSB/AM/CW/RTTY/FM mode, and PTT. It intentionally does not expose unrestricted memory writes or arbitrary CI-V commands. The operator remains responsible for transmit permissions, licensed bands, antenna, power, local regulations, and station identification. Do not enable guest transmit control on an unattended station.

## Checks

```bash
npm run check
npm test
python3 -m py_compile soundshare.py client/main.py client/ic7300.py
python3 -m unittest test/test_ic7300.py
```

## Bandwidth and quality

Raw 48 kHz PCM16 mono uses approximately 768 kbit/s in the active direction, excluding protocol overhead. It preserves sample values but does not add packet recovery, congestion control, or digital processing. The actual sound still depends on microphone placement, the hardware audio path, device drivers, and network quality.
