import express from 'express';
import { createServer } from 'node:http';
import { WebSocketServer, WebSocket } from 'ws';
import { RoomError, RoomStore } from './rooms.mjs';

const rooms = new RoomStore();
const sessions = new WeakMap();
const port = Number(process.env.PORT || 3000);

const app = express();
const server = createServer(app);
const wss = new WebSocketServer({ server, path: '/socket', maxPayload: 256 * 1024 });

const pttTimers = new Map();

app.disable('x-powered-by');
app.use((req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  next();
});
app.get('/health', (_req, res) => res.json({ ok: true, rooms: rooms.rooms.size }));
app.get('/', (_req, res) => res.json({ service: 'IcomShare relay', websocket: '/socket' }));

function send(socket, payload) {
  if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(payload));
}

function sendState(room) {
  send(room.admin, rooms.state(room));
  if (room.guest) send(room.guest, rooms.state(room));
}

function clearPttTimer(room) {
  const timer = pttTimers.get(room);
  if (timer) clearTimeout(timer);
  pttTimers.delete(room);
}

function forcePttOff(room) {
  const wasActive = room.radioTransmitting || pttTimers.has(room);
  clearPttTimer(room);
  room.radioTransmitting = false;
  room.radioTransmitter = null;
  if (wasActive) {
    send(room.admin, { type: 'radio-command', command: { action: 'ptt', active: false } });
  }
}

function schedulePttLimit(room) {
  clearPttTimer(room);
  if (room.pttLimitSeconds === 0) return;
  const timer = setTimeout(() => {
    forcePttOff(room);
    sendState(room);
  }, room.pttLimitSeconds * 1000);
  timer.unref();
  pttTimers.set(room, timer);
}

function relayAudio(socket, data) {
  const session = sessions.get(socket);
  if (!session) return;
  const room = session.room;
  if (!room || data.length < 10) return;
  const recipient = session.role === 'admin' ? room.guest : room.admin;
  if (recipient?.readyState === WebSocket.OPEN) recipient.send(data);
}

wss.on('connection', (socket) => {
  socket.on('message', (raw, isBinary) => {
    try {
      if (isBinary) return relayAudio(socket, raw);

      const message = JSON.parse(raw.toString());
      if (message.type === 'create') {
        if (sessions.has(socket)) throw new RoomError('Це з’єднання вже належить до кімнати.', 'ALREADY_IN_ROOM');
        const room = rooms.createRoom(socket);
        sessions.set(socket, { room, role: 'admin' });
        send(socket, { type: 'joined', role: 'admin', code: room.code });
        sendState(room);
        return;
      }

      if (message.type === 'join') {
        if (sessions.has(socket)) throw new RoomError('Це з’єднання вже належить до кімнати.', 'ALREADY_IN_ROOM');
        const room = rooms.joinRoom(message.code, socket);
        sessions.set(socket, { room, role: 'guest' });
        send(socket, { type: 'joined', role: 'guest', code: room.code });
        sendState(room);
        return;
      }

      if (message.type === 'set-radio-allowed') {
        const session = sessions.get(socket);
        if (!session) throw new RoomError('Спочатку приєднайтеся до кімнати, щоб дозволяти керування.', 'NO_ROOM');
        rooms.setRadioAllowed(session.room, socket, message.allowed);
        if (!message.allowed) forcePttOff(session.room);
        sendState(session.room);
        return;
      }

      if (message.type === 'set-radio-policy') {
        const session = sessions.get(socket);
        if (!session) throw new RoomError('Спочатку приєднайтеся до кімнати, щоб встановлювати обмеження.', 'NO_ROOM');
        rooms.setRadioPolicy(session.room, socket, message.policy || {});
        sendState(session.room);
        return;
      }

      if (message.type === 'set-tx-policy') {
        const session = sessions.get(socket);
        if (!session) throw new RoomError('Спочатку приєднайтеся до кімнати, щоб налаштовувати TX.', 'NO_ROOM');
        rooms.setTxPolicy(session.room, socket, message.seconds);
        if (session.room.radioTransmitting) schedulePttLimit(session.room);
        sendState(session.room);
        return;
      }

      if (message.type === 'radio-command') {
        const session = sessions.get(socket);
        if (!session) throw new RoomError('Спочатку приєднайтеся до кімнати, щоб керувати радіостанцією.', 'NO_ROOM');
        const command = rooms.acceptRadioCommand(session.room, socket, message.command);
        if (command.action === 'ptt') {
          if (command.active) schedulePttLimit(session.room);
          else clearPttTimer(session.room);
        }
        send(session.room.admin, { type: 'radio-command', command });
        if (command.action === 'ptt') sendState(session.room);
        return;
      }

      if (message.type === 'radio-state') {
        const session = sessions.get(socket);
        if (!session) throw new RoomError('Спочатку приєднайтеся до кімнати, щоб публікувати стан радіостанції.', 'NO_ROOM');
        rooms.updateRadioState(session.room, socket, message.radio || {});
        sendState(session.room);
        return;
      }
    } catch (error) {
      send(socket, {
        type: 'error',
        code: error.code || 'BAD_REQUEST',
        message: error instanceof SyntaxError ? 'Некоректний формат повідомлення.' : error.message,
      });
    }
  });

  socket.on('close', () => {
    const result = rooms.leave(socket);
    sessions.delete(socket);
    if (!result) return;
    if (result.closed) {
      clearPttTimer(result.room);
      if (result.room.guest) {
        send(result.room.guest, { type: 'room-closed', message: 'Адміністратор закрив кімнату.' });
        sessions.delete(result.room.guest);
      }
    } else {
      forcePttOff(result.room);
      sendState(result.room);
    }
  });
});

const heartbeat = setInterval(() => {
  for (const socket of wss.clients) {
    if (socket.readyState === WebSocket.OPEN) socket.ping();
  }
}, 25_000);
heartbeat.unref();

server.listen(port, '0.0.0.0', () => {
  console.log(`IcomShare relay listening on http://localhost:${port}`);
});
