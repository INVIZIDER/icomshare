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

test('room has one permanent administrator and optional guest', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);

  assert.equal(room.admin, admin);
  assert.equal(room.guest, guest);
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

test('administrator TX policy and transmitter state are synchronized', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);
  store.setRadioAllowed(room, admin, true);

  store.setTxPolicy(room, admin, 30);
  assert.equal(store.state(room).pttLimitSeconds, 30);
  store.acceptRadioCommand(room, guest, { action: 'ptt', active: true });
  assert.equal(store.state(room).radioTransmitting, true);
  assert.equal(store.state(room).radioTransmitter, 'guest');
  store.acceptRadioCommand(room, admin, { action: 'ptt', active: false });
  assert.equal(store.state(room).radioTransmitting, false);
  assert.equal(store.state(room).radioTransmitter, null);
  assert.throws(
    () => store.setTxPolicy(room, guest, 10),
    (error) => error.code === 'FORBIDDEN',
  );
});

test('PTT toggles belong to the participant pressing TX', () => {
  const store = new RoomStore();
  const admin = {};
  const guest = {};
  const room = store.createRoom(admin);
  store.joinRoom(room.code, guest);
  store.setRadioAllowed(room, admin, true);

  store.acceptRadioCommand(room, admin, { action: 'ptt', active: true });
  assert.throws(
    () => store.acceptRadioCommand(room, guest, { action: 'ptt', active: false }),
    (error) => error.code === 'PTT_FORBIDDEN',
  );

  store.acceptRadioCommand(room, guest, { action: 'ptt', active: true });
  assert.equal(store.state(room).radioTransmitter, 'guest');
  store.acceptRadioCommand(room, guest, { action: 'ptt', active: false });
  assert.equal(store.state(room).radioTransmitting, false);
});
