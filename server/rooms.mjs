import { randomInt } from 'node:crypto';

const CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const RADIO_ACTIONS = new Set(['set-frequency', 'set-mode', 'ptt']);
const RADIO_MODES = new Set(['LSB', 'USB', 'AM', 'CW', 'RTTY', 'FM']);

export class RoomStore {
  constructor() {
    this.rooms = new Map();
  }

  createRoom(admin) {
    let code;
    do {
      code = Array.from({ length: 6 }, () => CODE_ALPHABET[randomInt(CODE_ALPHABET.length)]).join('');
    } while (this.rooms.has(code));

    const room = {
      code,
      admin,
      guest: null,
      radioAvailable: false,
      radioFrequency: 0,
      radioMode: 'USB',
      radioTransmitting: false,
      radioTransmitter: null,
      pttLimitSeconds: 15,
    };
    this.rooms.set(code, room);
    return room;
  }

  joinRoom(code, guest) {
    const room = this.rooms.get(String(code).trim().toUpperCase());
    if (!room) throw new RoomError('Room not found. Check the code.', 'ROOM_NOT_FOUND');
    if (room.guest) throw new RoomError('The room already has a guest.', 'ROOM_FULL');
    room.guest = guest;
    return room;
  }

  findBySocket(socket) {
    for (const room of this.rooms.values()) {
      if (room.admin === socket || room.guest === socket) return room;
    }
    return null;
  }

  leave(socket) {
    const room = this.findBySocket(socket);
    if (!room) return null;
    if (room.admin === socket) {
      this.rooms.delete(room.code);
      return { room, closed: true };
    }
    room.guest = null;
    return { room, closed: false };
  }

  setTxPolicy(room, socket, seconds) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can configure TX safety.', 'FORBIDDEN');
    if (!Number.isInteger(seconds) || seconds < 0 || seconds > 600) {
      throw new RoomError('The TX limit must be 1–600 seconds, or 0 for unlimited.', 'INVALID_TX_POLICY');
    }
    room.pttLimitSeconds = seconds;
    return room;
  }

  acceptRadioCommand(room, socket, command) {
    if (!command || !RADIO_ACTIONS.has(command.action)) {
      throw new RoomError('Unknown radio command.', 'INVALID_RADIO_COMMAND');
    }
    if (socket !== room.admin && socket !== room.guest) {
      throw new RoomError('You are not a participant in this room.', 'FORBIDDEN');
    }
    if (command.action === 'set-frequency' && (!Number.isInteger(command.hz) || command.hz < 100000 || command.hz > 200000000)) {
      throw new RoomError('Frequency is outside the supported CAT range.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'set-mode' && !RADIO_MODES.has(command.mode)) {
      throw new RoomError('Unsupported radio mode.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'ptt' && typeof command.active !== 'boolean') {
      throw new RoomError('PTT must be true or false.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'ptt') {
      const transmitter = socket === room.admin ? 'admin' : 'guest';
      if (!command.active && socket === room.guest && room.radioTransmitting && room.radioTransmitter !== 'guest') {
        throw new RoomError('The administrator currently owns the transmitter.', 'PTT_FORBIDDEN');
      }
      room.radioTransmitting = command.active;
      room.radioTransmitter = command.active ? transmitter : null;
    }
    return { action: command.action, hz: command.hz, mode: command.mode, active: command.active };
  }

  updateRadioState(room, socket, radio) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can publish the radio station status.', 'FORBIDDEN');
    if (typeof radio.available === 'boolean') room.radioAvailable = radio.available;
    if (Number.isInteger(radio.frequency)) room.radioFrequency = radio.frequency;
    if (RADIO_MODES.has(radio.mode)) room.radioMode = radio.mode;
    if (typeof radio.transmitting === 'boolean') {
      room.radioTransmitting = radio.transmitting;
      if (!radio.transmitting) room.radioTransmitter = null;
    }
    return room;
  }

  state(room) {
    return {
      type: 'room-state',
      code: room.code,
      hasGuest: Boolean(room.guest),
      radioAvailable: room.radioAvailable,
      radioFrequency: room.radioFrequency,
      radioMode: room.radioMode,
      radioTransmitting: room.radioTransmitting,
      radioTransmitter: room.radioTransmitter,
      pttLimitSeconds: room.pttLimitSeconds,
    };
  }
}

export class RoomError extends Error {
  constructor(message, code) {
    super(message);
    this.name = 'RoomError';
    this.code = code;
  }
}
