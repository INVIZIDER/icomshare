import { randomInt } from 'node:crypto';

const CODE_ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
const MODES = new Set(['off', 'admin-listens', 'guest-listens']);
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
      mode: 'off',
      radioAllowed: false,
      radioAvailable: false,
      radioFrequency: 0,
      radioMode: 'USB',
      radioTransmitting: false,
      guestMinFrequency: 100000,
      guestMaxFrequency: 200000000,
      guestRadioModes: [...RADIO_MODES],
    };
    this.rooms.set(code, room);
    return room;
  }

  joinRoom(code, guest) {
    const room = this.rooms.get(String(code).trim().toUpperCase());
    if (!room) throw new RoomError('Room not found. Check the code.', 'ROOM_NOT_FOUND');
    if (room.guest) throw new RoomError('This room already has a guest.', 'ROOM_FULL');
    room.guest = guest;
    return room;
  }

  setMode(room, socket, mode) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can change the audio direction.', 'FORBIDDEN');
    if (!MODES.has(mode)) throw new RoomError('Unknown transmission mode.', 'INVALID_MODE');
    room.mode = mode;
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
    room.mode = 'off';
    room.radioAllowed = false;
    return { room, closed: false };
  }

  setRadioAllowed(room, socket, allowed) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can authorize radio control.', 'FORBIDDEN');
    room.radioAllowed = Boolean(allowed);
    return room;
  }

  setRadioPolicy(room, socket, policy) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can set guest radio limits.', 'FORBIDDEN');
    const minHz = Number(policy?.minHz);
    const maxHz = Number(policy?.maxHz);
    const modes = Array.isArray(policy?.modes) ? [...new Set(policy.modes)] : [];
    if (!Number.isInteger(minHz) || !Number.isInteger(maxHz) || minHz < 100000 || maxHz > 200000000 || minHz > maxHz) {
      throw new RoomError('Guest frequency range is invalid.', 'INVALID_RADIO_POLICY');
    }
    if (!modes.length || modes.some((mode) => !RADIO_MODES.has(mode))) {
      throw new RoomError('Select at least one valid guest radio mode.', 'INVALID_RADIO_POLICY');
    }
    room.guestMinFrequency = minHz;
    room.guestMaxFrequency = maxHz;
    room.guestRadioModes = modes;
    return room;
  }

  acceptRadioCommand(room, socket, command) {
    if (!command || !RADIO_ACTIONS.has(command.action)) {
      throw new RoomError('Unknown radio command.', 'INVALID_RADIO_COMMAND');
    }
    if (socket === room.guest && !room.radioAllowed) {
      throw new RoomError('Radio control has not been authorized by the administrator.', 'RADIO_FORBIDDEN');
    }
    if (socket !== room.admin && socket !== room.guest) {
      throw new RoomError('Not a participant in this room.', 'FORBIDDEN');
    }
    if (command.action === 'set-frequency' && (!Number.isInteger(command.hz) || command.hz < 100000 || command.hz > 200000000)) {
      throw new RoomError('Frequency is outside the supported CAT range.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'set-mode' && !RADIO_MODES.has(command.mode)) {
      throw new RoomError('Unsupported radio mode.', 'INVALID_RADIO_COMMAND');
    }
    if (socket === room.guest && command.action === 'set-frequency'
      && (command.hz < room.guestMinFrequency || command.hz > room.guestMaxFrequency)) {
      throw new RoomError('Frequency is outside the administrator-defined guest range.', 'RADIO_FORBIDDEN');
    }
    if (socket === room.guest && command.action === 'set-mode' && !room.guestRadioModes.includes(command.mode)) {
      throw new RoomError('This modulation mode is not allowed for the guest.', 'RADIO_FORBIDDEN');
    }
    if (command.action === 'ptt' && typeof command.active !== 'boolean') {
      throw new RoomError('PTT must be true or false.', 'INVALID_RADIO_COMMAND');
    }
    return { action: command.action, hz: command.hz, mode: command.mode, active: command.active };
  }

  updateRadioState(room, socket, radio) {
    if (room.admin !== socket) throw new RoomError('Only the administrator can publish radio state.', 'FORBIDDEN');
    if (typeof radio.available === 'boolean') room.radioAvailable = radio.available;
    if (Number.isInteger(radio.frequency)) room.radioFrequency = radio.frequency;
    if (RADIO_MODES.has(radio.mode)) room.radioMode = radio.mode;
    if (typeof radio.transmitting === 'boolean') room.radioTransmitting = radio.transmitting;
    return room;
  }

  state(room) {
    return {
      type: 'room-state',
      code: room.code,
      mode: room.mode,
      hasGuest: Boolean(room.guest),
      radioAllowed: room.radioAllowed,
      radioAvailable: room.radioAvailable,
      radioFrequency: room.radioFrequency,
      radioMode: room.radioMode,
      radioTransmitting: room.radioTransmitting,
      guestMinFrequency: room.guestMinFrequency,
      guestMaxFrequency: room.guestMaxFrequency,
      guestRadioModes: room.guestRadioModes,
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
