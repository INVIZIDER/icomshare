# SoundShare project instructions

- Use TypeScript and keep the React client and Node signaling server type-safe.
- Transport audio as raw PCM16 over binary WebSockets; do not introduce compressed codecs or browser audio processing.
- Keep all user-facing copy in Ukrainian.
- Preserve admin-only room mode controls and independent per-side device/volume settings.
- Validate with `npm run build`, `npm run lint`, and `npm test` after substantial changes.
- Do not commit secrets. Internet deployment must use HTTPS/WSS and an external TURN-like proxy is not applicable because transport is WebSocket-based.
