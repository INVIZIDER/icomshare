import test from 'node:test';
import assert from 'node:assert/strict';
import { RoomStore, RoomError } from '../server/rooms.mjs';

test('creates a six-character room and lets one guest join', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);

  assert.match(room.code, /^[A-Z2-9]{6}$/);
  assert.equal(store.joinRoom(room.code.toLowerCase(), guest), room);
  assert.equal(room.guest, guest);
  assert.throws(() => store.joinRoom(room.code, {}), RoomError);
});

test('only the admin can choose the audio direction', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);

  store.setMode(room, admin, 'admin-listens');
  assert.equal(room.mode, 'admin-listens');
  assert.throws(() => store.setMode(room, guest, 'guest-listens'), (error) => error.code === 'FORBIDDEN');
  assert.throws(() => store.setMode(room, admin, 'invalid'), (error) => error.code === 'INVALID_MODE');
});

test('leaving as admin closes the room while guest leaving keeps it available', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);

  const guestResult = store.leave(guest);
  assert.equal(guestResult.closed, false);
  assert.equal(room.guest, null);
  assert.equal(room.mode, 'off');

  const adminResult = store.leave(admin);
  assert.equal(adminResult.closed, true);
  assert.equal(store.rooms.size, 0);
});

test('only explicitly authorized guests can use radio controls', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);

  assert.throws(
    () => store.acceptRadioCommand(room, guest, { action: 'ptt', active: true }),
    (error) => error.code === 'RADIO_FORBIDDEN',
  );
  store.setRadioAllowed(room, admin, true);
  assert.deepEqual(
    store.acceptRadioCommand(room, guest, { action: 'set-frequency', hz: 14074000 }),
    { action: 'set-frequency', hz: 14074000, mode: undefined, active: undefined },
  );
  assert.throws(
    () => store.acceptRadioCommand(room, guest, { action: 'set-mode', mode: 'RAW' }),
    (error) => error.code === 'INVALID_RADIO_COMMAND',
  );
  assert.throws(
    () => store.setRadioAllowed(room, guest, true),
    (error) => error.code === 'FORBIDDEN',
  );
});

test('administrator radio policy restricts only the guest', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);
  store.setRadioAllowed(room, admin, true);
  store.setRadioPolicy(room, admin, {
    minHz: 14000000,
    maxHz: 14350000,
    modes: ['USB', 'LSB'],
  });

  assert.throws(
    () => store.acceptRadioCommand(room, guest, { action: 'set-frequency', hz: 7074000 }),
    (error) => error.code === 'RADIO_FORBIDDEN',
  );
  assert.throws(
    () => store.acceptRadioCommand(room, guest, { action: 'set-mode', mode: 'FM' }),
    (error) => error.code === 'RADIO_FORBIDDEN',
  );
  assert.equal(
    store.acceptRadioCommand(room, guest, { action: 'set-mode', mode: 'USB' }).mode,
    'USB',
  );
  assert.equal(
    store.acceptRadioCommand(room, admin, { action: 'set-frequency', hz: 7074000 }).hz,
    7074000,
  );
});
