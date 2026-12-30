"""Read-only Chromium AT-SPI adapter for the offline guest's private portal bus."""
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import threading
import time

from gi.repository import Gio, GLib

ROOT = '/org/a11y/atspi/accessible/root'
A = 'org.a11y.atspi.Accessible'
T = 'org.a11y.atspi.Text'
P = 'org.freedesktop.DBus.Properties'
REGISTRY = 'org.a11y.atspi.Registry'


def inspect(portal):
    def call(path, interface, method, sig=None, args=()):
        params = GLib.Variant(sig, args) if sig else None
        return portal.bus.call_sync(owner, path, interface, method, params, None, 0, 250, None).unpack()

    def prop(interface, key):
        return call(path, P, 'Get', '(ss)', (interface, key))[0]

    app = getattr(portal, 'app', None)
    if not app or app.poll() is not None:
        return {'state': 'app unavailable'}
    for owner in portal.dbus('ListNames', '()', ()):
        if not owner.startswith(':'):
            continue
        try:
            if (portal.dbus('GetConnectionUnixProcessID', '(s)', (owner,)) == app.pid
                    and call(ROOT, A, 'GetRoleName')[0] == 'application'):
                break
        except GLib.Error:
            continue
    else:
        return {'state': 'no application tree'}
    todo, visited, result = [(ROOT, None)], {}, []
    end = time.monotonic() + 3
    errors = 0
    while todo and len(visited) < 350 and time.monotonic() < end:
        path, parent = todo.pop()
        if path in visited:
            continue
        try:
            role = call(path, A, 'GetRoleName')[0]
            if 'password' in role.lower() or 'protected' in role.lower():
                continue
            flags = call(path, A, 'GetState')[0][0]
            node = dict(id=len(result), parent=parent, role=role, name=prop(A, 'Name')[:96],
                        focused=bool(flags & 1 << 12), editable=bool(flags & 1 << 7),
                        showing=bool(flags & 1 << 25))
            visited[path] = node['id']
            result.append(node)
            if node['editable'] or node['focused'] or role in ('push button', 'menu item', 'entry'):
                try:
                    node['screen'] = list(call(path, 'org.a11y.atspi.Component', 'GetExtents', '(u)', (0,))[0])
                except GLib.Error:
                    node['partial'] = True
                # Chromium's rich entry exposes a replacement character at the
                # root. Its paragraph owns the actual text and selection offsets.
                if node['editable'] and (node['focused'] or
                        (role == 'paragraph' and parent is not None and result[parent]['focused'])):
                    try:
                        node['text'] = call(path, T, 'GetText', '(ii)', (0, 512))[0][:512]
                        node['caret'] = prop(T, 'CaretOffset')
                        if call(path, T, 'GetNSelections')[0]:
                            node['selection'] = list(call(path, T, 'GetSelection', '(i)', (0,)))
                    except GLib.Error:
                        node['partial'] = True
            if role not in ('static', 'image', 'icon'):
                todo.extend((child, node['id']) for name, child in reversed(call(path, A, 'GetChildren')[0])
                            if name == owner)
        except GLib.Error:
            errors += 1
    return dict(state='observed', elements=result, truncated=bool(todo), errors=errors)


def input_state(portal):
    try:
        if not portal.dbus('NameHasOwner', '(s)', ('org.fcitx.Fcitx5',)):
            return 'no service'
        value = portal.bus.call_sync('org.fcitx.Fcitx5', '/controller', 'org.fcitx.Fcitx.Controller1',
                                     'CurrentInputMethod', None, None, 0, 350, None).unpack()[0]
        return value if value in ('pinyin', 'keyboard-us') else 'other'
    except GLib.Error:
        return 'unavailable'


def serve(portal):
    # One private, same-user read endpoint. No input, identifiers or commands accepted.
    address = Path(os.environ['XDG_RUNTIME_DIR']) / 'inspect.sock'
    address.unlink(missing_ok=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(address))
        server.listen(1)
        while True:
            conn, _ = server.accept()
            with conn:
                try:
                    data = inspect(portal)
                    data['inputMethod'] = input_state(portal)
                except (OSError, RuntimeError, GLib.Error, ValueError, AttributeError, IndexError):
                    data = {'state': 'tree unavailable'}
                try:
                    conn.settimeout(2)
                    conn.sendall(json.dumps(data, ensure_ascii=False).encode())
                except OSError:
                    pass


def enable(portal):
    # Same isolated bus and registry as the existing preview notification observer.
    os.environ['AT_SPI_BUS_ADDRESS'] = os.environ['DBUS_SESSION_BUS_ADDRESS']
    info = Gio.DBusNodeInfo.new_for_xml(
        '<node><interface name="org.a11y.Bus"><method name="GetAddress">'
        '<arg type="s" direction="out"/></method></interface>'
        '<interface name="org.a11y.Status"><property name="IsEnabled" type="b" access="read"/>'
        '<property name="ScreenReaderEnabled" type="b" access="read"/></interface></node>')

    def address(conn, sender, path, interface, method, args, call):
        call.return_value(GLib.Variant('(s)', (os.environ['AT_SPI_BUS_ADDRESS'],)))

    portal.bus.register_object('/org/a11y/bus', info.interfaces[0], address, None, None)
    portal.bus.register_object('/org/a11y/bus', info.interfaces[1], None, lambda *_: GLib.Variant('b', True), None)
    if portal.dbus('RequestName', '(su)', ('org.a11y.Bus', 4)) != 1:
        raise RuntimeError('Private accessibility bus unavailable')
    registry = subprocess.Popen(['/run/claude-workspace/at-spi2-registryd'], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(30):
        if portal.dbus('NameHasOwner', '(s)', (REGISTRY,)):
            break
        time.sleep(.05)
    else:
        registry.terminate()
        raise RuntimeError('No registry')
    os.environ.pop('NO_AT_BRIDGE', None)
    threading.Thread(target=serve, args=(portal,), daemon=True).start()
    return registry


def main():
    # Keep the checkout's chooser implementation and its stdin/stdout protocol intact.
    module = runpy.run_path('/usr/local/libexec/claude-native-dialogs')
    entry = module['main']
    registry = []

    class ObservedPortal(module['Portal']):
        def __init__(self, bus):
            super().__init__(bus)
            registry.append(enable(self))

    entry.__globals__['Portal'] = ObservedPortal
    sys.argv.append('--force-renderer-accessibility')
    try:
        return entry()
    finally:
        for process in registry:
            process.terminate()
            process.wait(timeout=3)


if __name__ == '__main__':
    sys.exit(main())
