# IcomShare

IcomShare is a Tkinter desktop application for private rooms with one administrator and one guest. Audio is sent as raw PCM16 mono over WebSocket, without Opus, MP3, AAC, compression, browser processing, noise suppression, echo cancellation, or automatic gain control.

## Features

- Create or join a room with a six-character code.
- Bidirectional PCM16 audio: transceiver RX is sent to the guest, while guest input is sent to the administrator's transceiver output path.
- Separate input/output audio devices selected by stable device name, remembered independently for administrator and guest.
- Audio starts automatically after joining, follows USB device reconnection, and exposes independent local gain controls.
- Live green/red input and output signal meters on both sides.
- Clear, neutral gray Tkinter desktop interface.
- IC-7300 USB CI-V CAT control for frequency, mode, and click-to-toggle TX.
- Guest control starts only after explicit administrator authorization.
- Administrator defines guest frequency range and allowed modulation modes.
- Administrator controls the PTT watchdog (1–600 seconds or unlimited), with visible TX source and emergency stop.
- CAT frequency and mode are polled automatically; the Apply frequency button, Enter, mode selection, mouse wheel, and band shortcuts apply changes.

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

Released desktop builds are self-contained and include their own Node.js runtime and relay dependencies. The desktop client starts the bundled relay automatically when an administrator creates a room with `ws://localhost:3000/socket` and the port is closed. It waits up to 10 seconds for the relay and stops it when the application exits. Guest connections and remote server addresses do not start the local relay.

To run the relay manually instead, start it in one terminal:

```bash
npm start
```

Then start the desktop client in another terminal:

```bash
. .venv/bin/activate
python icomshare.py
```

The default server URL is `ws://localhost:3000/socket`. To use another computer or server, change the URL at the bottom of the welcome screen, or set `ICOMSHARE_URL` before launching.

For Internet deployment, terminate TLS with an HTTPS/WSS reverse proxy. Room codes are temporary invitation capabilities, not authenticated accounts.

## Packaged applications

The Linux artifacts are created in `dist/`:

- `IcomShare-x86_64.AppImage`
- `IcomShare`

Build the AppImage locally with:

```bash
.venv/bin/pip install -r requirements-dev.txt
packaging/build-appimage.sh
```

A native Windows `.exe` must be compiled on Windows because PyInstaller does not cross-compile native Windows binaries from Linux. The workflow `.github/workflows/windows-build.yml` builds `IcomShare-Windows-x64/IcomShare.exe` when run through **Actions → Build Windows client → Run workflow**. Upload that artifact instead of moving the Linux executable to Windows.

To build locally on Windows with Python 3.12 installed:

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build-windows.ps1
```

The result is `dist\IcomShare.exe`.

## Network and ports

Only the computer running the relay server accepts incoming connections. Guest and administrator clients normally need outbound access only.

- Same computer: `ws://localhost:3000/socket`
- LAN: find the server's private IPv4 address (for example `192.168.1.20`) and use `ws://192.168.1.20:3000/socket`
- Internet: expose a server, preferably through an HTTPS/WSS reverse proxy on TCP 443, and use `wss://your-domain.example/socket`

For direct Internet testing without a reverse proxy, forward **TCP 3000** on the router to the relay computer and permit TCP 3000 in that computer's firewall. This exposes an unencrypted `ws://` service and is not recommended for a public deployment. A public IP address alone is not enough; the forwarding and firewall rules must exist.

For production, forward only TCP 443 to an HTTPS reverse proxy, keep port 3000 bound to a private interface/firewall rule behind the proxy, and terminate TLS at the proxy. No UDP, TURN, or WebRTC port range is used. Clients do not need router port forwarding for audio or USB/radio control because both travel over the outbound WebSocket connection.

## IC-7300 remote control

1. Connect the IC-7300 USB cable to the administrator computer.
2. In IcomShare, create a room and select the IC-7300 USB CAT serial port. Do not select the USB audio device as the CAT port.
3. Choose the baud rate configured under the radio's SET > Connectors > CI-V settings. The application currently uses CI-V address `94h`.
4. Connect the CAT port, verify the displayed frequency, then enable **Allow the connected guest to tune and transmit** if appropriate.
5. Use **TX** as a click-to-toggle control while monitoring the radio and its audio path. One click starts TX and a second click stops it; the administrator-configured watchdog provides a secondary stop. The same administrator can trigger emergency PTT off at any time.

Before enabling guest control, the administrator can set an allowed frequency range and select the modulation modes the guest may use. These limits are enforced both in the guest interface and again by the relay server. Administrator commands are not restricted by the guest policy.

The CAT implementation supports frequency, USB/LSB/AM/CW/RTTY/FM mode, and PTT. It intentionally does not expose unrestricted memory writes or arbitrary CI-V commands. The operator remains responsible for transmit permissions, licensed bands, antenna, power, local regulations, and station identification. Do not enable guest transmit control on an unattended station.

## Checks

```bash
npm run check
npm test
python3 -m py_compile icomshare.py client/main.py client/ic7300.py
python3 -m unittest test/test_ic7300.py
```

## Bandwidth and quality

Raw 48 kHz PCM16 mono uses approximately 768 kbit/s in the active direction, excluding protocol overhead. It preserves sample values but does not add packet recovery, congestion control, or digital processing. The actual sound still depends on microphone placement, the hardware audio path, device drivers, and network quality.
