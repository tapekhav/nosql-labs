/* global connect, EJSON, print, quit, sleep */
'use strict';
const fs = require('fs');
const crypto = require('crypto');
const credentials = JSON.parse(fs.readFileSync('/var/lib/mongodb-lab/credentials.json', 'utf8'));
const action = process.env.LAB_ACTION;
function check(value, message) {
  if (!value) { const error = new Error(message); error.labSafe = true; throw error; }
}
function auth(database, user, password) {
  const result = database.auth(user, password);
  return result === true || result === 1 || Boolean(result && result.ok === 1);
}
function ok(result, message) { check(result.ok === 1 && !(result.writeErrors || []).length, message); return result; }
function connection(user = 'lab_admin', password = credentials.admin, authDB = 'admin') {
  const database = connect('mongodb://127.0.0.1:27017/' + authDB + '?serverSelectionTimeoutMS=3000');
  check(auth(database, user, password), 'Authentication failed');
  return database;
}
function snapshot(database) {
  const documents = database.getSiblingDB('lab_catalog').books.find().sort({_id: 1}).toArray();
  return {count: documents.length, sha256: crypto.createHash('sha256').update(EJSON.stringify(documents, {relaxed: false})).digest('hex')};
}
function denied(database, command, message) {
  let result;
  try { result = database.runCommand(command); } catch (error) {
    if (error.code === 13) return;
    throw error;
  }
  check(result.ok === 0 && result.code === 13, message + ': expected Unauthorized (13)');
}
function ensureUser(database, name, password, roles) {
  if (database.getUser(name)) database.updateUser(name, {pwd: password, roles});
  else database.createUser({user: name, pwd: password, roles});
}
function seed(admin) {
  const catalog = admin.getSiblingDB('lab_catalog');
  const archive = admin.getSiblingDB('lab_archive');
  for (let i = 0; i < 100; i++) catalog.books.updateOne({_id: i}, {$setOnInsert: {title: 'Book ' + i, price: i * 100}}, {upsert: true});
  catalog.private_notes.updateOne({_id: 'private'}, {$setOnInsert: {text: 'Synthetic private note'}}, {upsert: true});
  archive.events.updateOne({_id: 'seed'}, {$setOnInsert: {kind: 'seed', synthetic: true}}, {upsert: true});
  const readerRole = {privileges: [{resource: {db: 'lab_catalog', collection: 'books'}, actions: ['find']}], roles: []};
  if (catalog.getRole('books_reader')) catalog.updateRole('books_reader', readerRole);
  else catalog.createRole({role: 'books_reader', ...readerRole});
  const writerRole = {privileges: [{resource: {db: 'lab_archive', collection: 'events'}, actions: ['find', 'insert', 'update', 'remove']}], roles: []};
  if (archive.getRole('events_writer')) archive.updateRole('events_writer', writerRole);
  else archive.createRole({role: 'events_writer', ...writerRole});
  ensureUser(catalog, 'lab_reader', credentials.reader, [{role: 'books_reader', db: 'lab_catalog'}]);
  ensureUser(archive, 'lab_writer', credentials.writer, [{role: 'events_writer', db: 'lab_archive'}]);
}
function roles(admin) {
  const catalog = admin.getSiblingDB('lab_catalog');
  const archive = admin.getSiblingDB('lab_archive');
  check(catalog.getUser('lab_reader') && archive.getUser('lab_writer'), 'Run seed first');
  const before = JSON.stringify(snapshot(admin));
  const privateBefore = EJSON.stringify(catalog.private_notes.find().sort({_id: 1}).toArray());
  const reader = () => connection('lab_reader', credentials.reader, 'lab_catalog');
  const readCommand = {find: 'books', filter: {_id: 0}};
  const probeId = crypto.randomUUID();
  const insertCommand = {insert: 'books', documents: [{_id: probeId, synthetic: true}]};
  ok(reader().runCommand(readCommand), 'Reader must read books');
  denied(reader(), {find: 'private_notes', filter: {}}, 'Reader must not read private notes');
  denied(reader(), insertCommand, 'Reader must not insert');
  catalog.revokeRolesFromUser('lab_reader', ['books_reader']);
  denied(reader(), readCommand, 'Revoked role must prevent reading');
  catalog.grantRolesToUser('lab_reader', ['books_reader']);
  ok(reader().runCommand(readCommand), 'Reassigned role must allow reading');
  let bookInserted = false;
  try {
    catalog.updateRole('books_reader', {privileges: [{resource: {db: 'lab_catalog', collection: 'books'}, actions: ['find', 'insert']}]});
    ok(reader().runCommand(insertCommand), 'Modified role must allow inserting');
    bookInserted = true;
  } finally {
    catalog.updateRole('books_reader', {privileges: [{resource: {db: 'lab_catalog', collection: 'books'}, actions: ['find']}]});
    if (bookInserted) catalog.books.deleteOne({_id: probeId});
  }
  denied(reader(), insertCommand, 'Narrowed role must forbid inserting');
  const writer = connection('lab_writer', credentials.writer, 'lab_archive');
  let eventInserted = false;
  try {
    ok(writer.runCommand({insert: 'events', documents: [{_id: probeId, kind: 'permission-check'}]}), 'Writer must insert events');
    eventInserted = true;
    ok(writer.runCommand({find: 'events', filter: {_id: probeId}}), 'Writer must read events');
    ok(writer.runCommand({update: 'events', updates: [{q: {_id: probeId}, u: {$set: {kind: 'updated'}}}]}), 'Writer must update events');
    ok(writer.runCommand({delete: 'events', deletes: [{q: {_id: probeId}, limit: 1}]}), 'Writer must remove events');
    eventInserted = false;
  } finally {
    if (eventInserted) archive.events.deleteOne({_id: probeId});
  }
  denied(writer.getSiblingDB('lab_catalog'), readCommand, 'Writer must not read catalog');
  if (catalog.getUser('lab_temporary')) catalog.dropUser('lab_temporary');
  if (catalog.getRole('temporary_reader')) catalog.dropRole('temporary_reader');
  catalog.createRole({role: 'temporary_reader', privileges: [{resource: {db: 'lab_catalog', collection: 'books'}, actions: ['find']}], roles: []});
  catalog.createUser({user: 'lab_temporary', pwd: credentials.temporary, roles: ['temporary_reader']});
  ok(connection('lab_temporary', credentials.temporary, 'lab_catalog').runCommand(readCommand), 'Temporary user must read');
  catalog.dropUser('lab_temporary');
  catalog.dropRole('temporary_reader');
  check(catalog.getUser('lab_temporary') === null && catalog.getRole('temporary_reader') === null, 'Temporary entities remain');
  check(catalog.getUser('lab_reader') && archive.getUser('lab_writer'), 'Main users must remain');
  check(before === JSON.stringify(snapshot(admin)), 'Permission checks changed books');
  check(privateBefore === EJSON.stringify(catalog.private_notes.find().sort({_id: 1}).toArray()), 'Permission checks changed private notes');
  print('Roles: find-only, revoke/reassign, modify/narrow, events writer, temporary deletion verified.');
}
try {
  if (action === 'bootstrap') {
    const admin = connect('mongodb://127.0.0.1:27017/admin?serverSelectionTimeoutMS=3000');
    let authenticated = false;
    try { authenticated = auth(admin, 'lab_admin', credentials.admin); } catch (_) { /* Первый запуск: localhost exception. */ }
    if (!authenticated) {
      admin.createUser({user: 'lab_admin', pwd: credentials.admin, roles: ['root']});
      check(auth(admin, 'lab_admin', credentials.admin), 'Admin bootstrap failed');
    }
    ensureUser(admin, 'lab_monitor', credentials.monitor, [{role: 'clusterMonitor', db: 'admin'}, {role: 'read', db: 'local'}]);
    print('Admin and isolated monitoring account ready.');
  } else {
    const admin = connection();
    switch (action) {
      case 'ping': ok(admin.runCommand({ping: 1}), 'Ping failed'); print('Authenticated ping: OK'); break;
      case 'seed': seed(admin); print('Synthetic seed and roles ready (idempotent).'); break;
      case 'roles': roles(admin); break;
      case 'snapshot': print(JSON.stringify(snapshot(admin))); break;
      case 'restore-state': {
        const exists = admin.getSiblingDB('lab_catalog').getCollectionNames().includes('books');
        print(JSON.stringify(exists ? snapshot(admin) : null)); break;
      }
      case 'drop-books': {
        const catalog = admin.getSiblingDB('lab_catalog');
        if (catalog.getCollectionNames().includes('books')) check(catalog.books.drop(), 'Books drop failed');
        check(!catalog.getCollectionNames().includes('books'), 'Books still exists after drop');
        print('Confirmed absent: lab_catalog.books'); break;
      }
      case 'load': {
        const seconds = Number(process.env.LAB_SECONDS);
        check(Number.isInteger(seconds) && seconds >= 1 && seconds <= 3600, 'Load seconds must be 1..3600');
        const catalog = admin.getSiblingDB('lab_catalog');
        check(catalog.books.countDocuments({}) >= 100, 'Run seed before load');
        const events = admin.getSiblingDB('lab_archive').events;
        const end = Date.now() + seconds * 1000;
        let operations = 0;
        print('Load started: ' + new Date().toISOString());
        while (Date.now() < end) {
          catalog.books.find({_id: {$gte: operations % 100}}).limit(20).toArray();
          events.updateOne({_id: 'load-' + operations % 1000}, {$set: {kind: 'load', value: operations}}, {upsert: true});
          operations += 1;
        }
        check(events.countDocuments({kind: 'load'}) <= 1000, 'Load data limit exceeded');
        print(JSON.stringify({end: new Date().toISOString(), iterations: operations, seconds})); break;
      }
      case 'verify': {
        ok(admin.runCommand({ping: 1}), 'Ping failed');
        const options = ok(admin.runCommand({getCmdLineOpts: 1}), 'Cannot read MongoDB options');
        check(options.parsed.security.authorization === 'enabled', 'Authorization is not enabled');
        check(options.parsed.net.bindIp === '127.0.0.1', 'MongoDB must bind loopback');
        check(snapshot(admin).count >= 100, 'Seed books missing');
        const monitor = admin.getUser('lab_monitor');
        check(monitor && monitor.roles.every(r => ['clusterMonitor', 'read'].includes(r.role)), 'Monitor privileges invalid');
        ok(connection('lab_monitor', credentials.monitor).runCommand({serverStatus: 1}), 'Monitor cannot read serverStatus');
        denied(connection('lab_monitor', credentials.monitor).getSiblingDB('lab_catalog'), {insert: 'books', documents: [{_id: 'monitor-probe'}]}, 'Monitor must not insert');
        print('MongoDB auth, loopback, seed and monitor privileges verified.'); break;
      }
      default: throw new Error('Unknown internal MongoDB action');
    }
  }
} catch (error) {
  // Драйверные сообщения могут содержать параметры подключения: выводим только безопасный код.
  print('MongoDB action failed: ' + action + '; ' + (error.labSafe ? error.message : 'code=' + (Number(error.code) || 'driver-error')));
  quit(1);
}
