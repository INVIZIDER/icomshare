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
      radioAllowed: false,
      radioAvailable: false,
      radioFrequency: 0,
      radioMode: 'USB',
      radioTransmitting: false,
      radioTransmitter: null,
      pttLimitSeconds: 15,
      guestMinFrequency: 100000,
      guestMaxFrequency: 200000000,
      guestRadioModes: [...RADIO_MODES],
    };
    this.rooms.set(code, room);
    return room;
  }

  joinRoom(code, guest) {
    const room = this.rooms.get(String(code).trim().toUpperCase());
    if (!room) throw new RoomError('Кімнату не знайдено. Перевірте код.', 'ROOM_NOT_FOUND');
    if (room.guest) throw new RoomError('У кімнаті вже є гість.', 'ROOM_FULL');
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
    room.radioAllowed = false;
    return { room, closed: false };
  }

  setRadioAllowed(room, socket, allowed) {
    if (room.admin !== socket) throw new RoomError('Лише адміністратор може дозволяти керування радіостанцією.', 'FORBIDDEN');
    room.radioAllowed = Boolean(allowed);
    return room;
  }

  setRadioPolicy(room, socket, policy) {
    if (room.admin !== socket) throw new RoomError('Лише адміністратор може встановлювати обмеження для гостя.', 'FORBIDDEN');
    const minHz = Number(policy?.minHz);
    const maxHz = Number(policy?.maxHz);
    const modes = Array.isArray(policy?.modes) ? [...new Set(policy.modes)] : [];
    if (!Number.isInteger(minHz) || !Number.isInteger(maxHz) || minHz < 100000 || maxHz > 200000000 || minHz > maxHz) {
      throw new RoomError('Некоректний діапазон частот гостя.', 'INVALID_RADIO_POLICY');
    }
    if (!modes.length || modes.some((mode) => !RADIO_MODES.has(mode))) {
      throw new RoomError('Виберіть щонайменше один коректний режим радіостанції для гостя.', 'INVALID_RADIO_POLICY');
    }
    room.guestMinFrequency = minHz;
    room.guestMaxFrequency = maxHz;
    room.guestRadioModes = modes;
    return room;
  }

  setTxPolicy(room, socket, seconds) {
    if (room.admin !== socket) throw new RoomError('Лише адміністратор може налаштовувати безпеку TX.', 'FORBIDDEN');
    if (!Number.isInteger(seconds) || seconds < 0 || seconds > 600) {
      throw new RoomError('Ліміт TX має бути від 1 до 600 секунд або 0 для без обмеження.', 'INVALID_TX_POLICY');
    }
    room.pttLimitSeconds = seconds;
    return room;
  }

  acceptRadioCommand(room, socket, command) {
    if (!command || !RADIO_ACTIONS.has(command.action)) {
      throw new RoomError('Невідома команда радіостанції.', 'INVALID_RADIO_COMMAND');
    }
    if (socket === room.guest && !room.radioAllowed) {
      throw new RoomError('Адміністратор не дозволив керування радіостанцією.', 'RADIO_FORBIDDEN');
    }
    if (socket !== room.admin && socket !== room.guest) {
      throw new RoomError('Ви не є учасником цієї кімнати.', 'FORBIDDEN');
    }
    if (command.action === 'set-frequency' && (!Number.isInteger(command.hz) || command.hz < 100000 || command.hz > 200000000)) {
      throw new RoomError('Частота поза підтримуваним діапазоном CAT.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'set-mode' && !RADIO_MODES.has(command.mode)) {
      throw new RoomError('Непідтримуваний режим радіостанції.', 'INVALID_RADIO_COMMAND');
    }
    if (socket === room.guest && command.action === 'set-frequency'
      && (command.hz < room.guestMinFrequency || command.hz > room.guestMaxFrequency)) {
      throw new RoomError('Частота поза дозволеним адміністратором діапазоном гостя.', 'RADIO_FORBIDDEN');
    }
    if (socket === room.guest && command.action === 'set-mode' && !room.guestRadioModes.includes(command.mode)) {
      throw new RoomError('Цей режим модуляції не дозволено для гостя.', 'RADIO_FORBIDDEN');
    }
    if (command.action === 'ptt' && typeof command.active !== 'boolean') {
      throw new RoomError('PTT має бути true або false.', 'INVALID_RADIO_COMMAND');
    }
    if (command.action === 'ptt') {
      room.radioTransmitting = command.active;
      room.radioTransmitter = command.active ? (socket === room.admin ? 'admin' : 'guest') : null;
    }
    return { action: command.action, hz: command.hz, mode: command.mode, active: command.active };
  }

  updateRadioState(room, socket, radio) {
    if (room.admin !== socket) throw new RoomError('Лише адміністратор може публікувати стан радіостанції.', 'FORBIDDEN');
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
      radioAllowed: room.radioAllowed,
      radioAvailable: room.radioAvailable,
      radioFrequency: room.radioFrequency,
      radioMode: room.radioMode,
      radioTransmitting: room.radioTransmitting,
      radioTransmitter: room.radioTransmitter,
      pttLimitSeconds: room.pttLimitSeconds,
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
