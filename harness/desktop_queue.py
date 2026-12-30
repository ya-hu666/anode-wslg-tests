"""Per-user FIFO. The existing Windows byte lock stays held through restoration."""
from contextlib import closing, contextmanager
import hashlib
import json
import math
import msvcrt
import os
from pathlib import Path
import secrets
import sqlite3
import time

import psutil

WINDOW = 300


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def try_lock(folder):
    handle = (folder / 'guard.lock').open('a+b')
    try:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        return handle
    except PermissionError:
        handle.close()
        return None
    except BaseException:
        handle.close()
        raise


def alive(item):
    try:
        return psutil.Process(item['pid']).create_time() == item['born']
    except psutil.NoSuchProcess:
        return False


class Queue:
    def __init__(self, folder, clock=time.time, *, interval=90):
        self.interval = interval
        self.folder = Path(folder)
        self.clock = clock
        self.identity = dict(pid=os.getpid(), born=psutil.Process().create_time(),
                             connection=secrets.token_hex(16))
        self.handle = None

    def mine(self, item):
        return item.get('connection') == self.identity['connection']

    @contextmanager
    def transaction(self):
        # One small document makes moving the head and rotating credentials atomic.
        # Never run a system check or wait for another process inside this transaction.
        with closing(sqlite3.connect(self.folder / 'queue-v1.sqlite', timeout=4)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS fifo(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL)')
            row = db.execute('SELECT data FROM fifo WHERE id=1').fetchone()
            state = json.loads(row[0]) if row else dict(line=[], owner=None)
            before = json.dumps(state)
            yield state
            after = json.dumps(state)
            if before != after:
                db.execute('INSERT OR REPLACE INTO fifo VALUES(1, ?)', (after,))

    @staticmethod
    def pause(item, now):
        item['until'] = now + WINDOW
        item['connection'] = None
        if 'deadline' in item:
            item['remaining'] = max(0, item.pop('deadline') - now)

    def update(self, state, now, busy):
        items = state['line']
        for item in items[:]:
            if 'until' in item:
                if now >= item['until']:
                    items.remove(item)
            elif not alive(item):
                # Abrupt exits skip stdio teardown. Bound orphan lifetime even
                # when nobody queries the queue for several minutes.
                self.pause(item, min(now, item.get('seen', now) + item.get('interval', 90)))
                if now >= item['until']:
                    items.remove(item)
        if not items or state['owner'] or busy:
            return
        first = items[0]
        if 'until' in first:
            return
        if now >= first.get('deadline', math.inf):
            items.pop(0)
            first.pop('deadline')
            first['misses'] += 1
            if first['misses'] < 2:
                items.append(first)
        if items and 'until' not in items[0] and 'deadline' not in items[0]:
            items[0]['deadline'] = now + items[0].pop('remaining', WINDOW)

    def request(self, action='status', token=None):
        # Probe the legacy lock even when older clients have no FIFO record.
        candidate = None
        issued = None
        claimed = False
        try:
            with self.transaction() as state:
                now = self.clock()
                owner = state['owner']
                if not owner:
                    candidate = try_lock(self.folder)
                busy = bool(owner or not candidate)
                self.update(state, now, busy)
                line = state['line']
                item = next((x for x in line if self.mine(x)), None)
                if item and now - item.get('seen', 0) >= 10:
                    item['seen'] = now
                if action == 'resume':
                    if item or (owner and self.mine(owner)):
                        raise RuntimeError('Connection already registered')
                    item = next((x for x in line if 'until' in x and
                                 secrets.compare_digest(x['proof'], digest(token))), None)
                    if not item:
                        raise RuntimeError('No matching disconnected ticket')
                    item.pop('until')
                    item.update(self.identity, seen=now, interval=self.interval)
                    issued = secrets.token_urlsafe(32)
                    item['proof'] = digest(issued)
                elif item and action == 'disconnect':
                    self.pause(item, now)
                    item = None
                elif item and action == 'cancel':
                    line.remove(item)
                    item = None
                elif not item and action in ('enqueue', 'start') and not (owner and self.mine(owner)):
                    issued = secrets.token_urlsafe(32)
                    item = dict(self.identity, seen=now, interval=self.interval,
                                misses=0, proof=digest(issued))
                    line.append(item)
                self.update(state, now, busy)
                ready = bool(item and not busy and line[0] is item)
                if ready and action == 'start':
                    line.pop(0)
                    state['owner'] = dict(self.identity, baseline=None)
                    claimed = True
                    item = None
                recovering = bool(owner and (owner.get('recovering') or not alive(owner)))
                position = line.index(item) + 1 if item else None
                status = ('starting' if claimed else 'ready' if ready else 'queued' if item
                          else 'recovering' if recovering else 'busy' if busy or line else 'idle')
                info = dict(state=status, active=False, desktopBusy=busy or claimed,
                            recoveryPending=recovering, waiting=len(line), position=position,
                            tasksAhead=position - 1 if item else None,
                            checkAfterSeconds=30 if position == 1 else 90)
                if item:
                    info['misses'] = item['misses']
                    if ready:
                        info['claimSecondsLeft'] = math.ceil(item['deadline'] - now)
                    if issued:
                        info['resumeToken'] = issued
            if claimed:
                self.handle, candidate = candidate, None
            return info
        finally:
            if candidate:
                candidate.close()

    def record(self, baseline):
        with self.transaction() as state:
            owner = state['owner']
            if not owner or not self.mine(owner) or not self.handle:
                raise RuntimeError('Lost desktop admission')
            owner['baseline'] = baseline

    def release(self, verified):
        if self.handle is None:
            return
        try:
            with self.transaction() as state:
                owner = state['owner']
                if not owner or not self.mine(owner):
                    raise RuntimeError('Lost desktop ownership')
                if verified:
                    state['owner'] = None
                    self.update(state, self.clock(), False)
                else:
                    owner['recovering'] = True
        finally:
            self.handle.close()
            self.handle = None

    def recover(self, verify):
        # A crashed controller may have lost its OS lock before SYSTEM restored RDP.
        with self.transaction() as state:
            owner = state['owner']
            if not owner or not (owner.get('recovering') or not alive(owner)):
                return
            handle = try_lock(self.folder)
        if handle:
            with handle:
                current = verify()
                if owner['baseline'] is not None and current != owner['baseline']:
                    raise RuntimeError('Guard restoration mismatch')
                with self.transaction() as state:
                    if state['owner'] == owner:
                        state['owner'] = None
                        self.update(state, self.clock(), False)
