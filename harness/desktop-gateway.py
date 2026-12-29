"""Read the selected Windows Gateway. The real key never goes into an Electron profile."""
from contextlib import contextmanager
import base64
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import ssl
import threading
import uuid
import struct
import zlib

HERE = Path(__file__).resolve().parent


def target(url):
    if not isinstance(url, str) or '?' in url or '#' in url:
        raise ValueError('Gateway URL')
    host, path = runpy.run_path(str(globals().get('SOURCE_ROOT', HERE.parents[1]) / 'work/linux/claude-desktop-drop'))['https_target'](url)
    path = path.rstrip('/')
    return host, path + ('/models' if path.endswith('/v1') else '/v1/models')


def selected(local):
    def read(path):
        return json.loads(path.read_bytes())
    if read(local / 'Claude/claude_desktop_config.json').get('deploymentMode') != '3p':
        raise ValueError('No active third-party profile')
    root = local / 'Claude-3p/configLibrary'
    meta = read(root / '_meta.json')
    ident = str(uuid.UUID(meta['appliedId']))
    if not any(row.get('id') == ident for row in meta['entries']):
        raise ValueError('Unknown profile')
    config = read(root / (ident + '.json'))
    scheme = config.get('inferenceGatewayAuthScheme', 'bearer')
    if config['inferenceProvider'] != 'gateway' or scheme not in ('bearer', 'x-api-key'):
        raise ValueError('Unsupported Gateway')
    base = config['inferenceGatewayBaseUrl']
    target(base)
    binding = hashlib.sha256(json.dumps([ident, base, scheme]).encode()).digest()
    return base, scheme, binding


def protect(raw, binding, encrypt):
    """Windows DPAPI, current user, UI disabled. Bind the override to profile + URL + auth."""
    import ctypes as ct
    from ctypes import wintypes

    class Blob(ct.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ct.c_void_p)]

    def blob(data):
        return Blob(len(data), ct.cast(ct.create_string_buffer(data), ct.c_void_p))

    dll = ct.WinDLL('crypt32', use_last_error=True)
    call = dll.CryptProtectData if encrypt else dll.CryptUnprotectData
    out = Blob()
    if not call(ct.byref(blob(raw)), None, ct.byref(blob(binding)), None, None, 1, ct.byref(out)):
        raise ct.WinError(ct.get_last_error())
    try:
        return ct.string_at(out.data, out.size)
    finally:
        ct.memset(out.data, 0, out.size)
        ct.windll.kernel32.LocalFree(ct.c_void_p(out.data))


def credentials(configure=False):
    local = Path(os.environ['LOCALAPPDATA'])
    base, scheme, binding = selected(local)
    path = local / 'Claude-WSL-TestGateway' / (binding.hex() + '.bin')
    if configure:
        import getpass
        if not sys.stdin.isatty():
            raise ValueError('Interactive console required')
        print('测试目标', target(base)[0], '，请确认是你信任的网关。取消请按 Ctrl+C。')
        key = getpass.getpass('专用 Gateway API Key（不回显）> ')
        if not valid_key(key):
            raise ValueError('Invalid key')
        data = protect(key.encode(), binding, True)
        path.parent.mkdir(exist_ok=True)
        tmp = path.with_suffix('.' + uuid.uuid4().hex)
        tmp.write_bytes(data)
        os.replace(tmp, path)
    # Never send an opaque Desktop storage value or silently switch credentials.
    key = protect(path.read_bytes(), binding, False).decode()
    if not valid_key(key):
        raise ValueError('Missing key')
    return [base, scheme, key]


def valid_key(key):
    return isinstance(key, str) and bool(re.fullmatch(r'[!-~]{1,8192}', key))


def request(base, scheme, key, message=None, *, windows=False):
    """Use the namespace proxy on Linux and the local network for explicit Windows tests only."""
    host, path = target(base)
    if scheme not in ('bearer', 'x-api-key') or not valid_key(key):
        raise ValueError('Invalid auth')
    headers = {'anthropic-version': '2023-06-01', 'Accept': 'application/json'}
    if scheme == 'bearer':
        headers['Authorization'] = 'Bearer ' + key
    else:
        headers['x-api-key'] = key
    if windows and os.name != 'nt':
        raise ValueError('Local networking is Windows-only')
    address = (host, 443) if windows else ('127.0.0.1', 3128)
    conn = http.client.HTTPSConnection(*address, timeout=22, context=ssl.create_default_context())
    try:
        if not windows:
            conn.set_tunnel(host, 443)
        if message is None:
            conn.request('GET', path, headers=headers)
        else:
            headers['Content-Type'] = 'application/json'
            conn.request('POST', path.removesuffix('models') + 'messages', body=message, headers=headers)
        response = conn.getresponse()
        if response.status != 200:
            print('CW_GATEWAY_HTTP', response.status, flush=True)
            raise SystemExit(2)
        raw = response.read(1048577)
        if len(raw) > 1048576:
            raise ValueError('Oversized response')
        return json.loads(raw)
    finally:
        conn.close()


def models(auth, *, windows=False):
    rows = request(*auth, windows=windows)['data']
    ids = [row['id'] for row in rows if isinstance(row, dict)
           and re.fullmatch(r'[a-zA-Z0-9._:/@-]{1,200}', row.get('id', ''))
           and 'claude' in row['id'].lower() and auth[2] not in row['id']]
    if not ids:
        print('CW_NO_MODELS', flush=True)
        raise SystemExit(2)
    return json.dumps({'data': [dict(id=name, type='model', display_name=name)
                                for name in ids], 'has_more': False}).encode()


def probe(raw, body):
    """Accept only Desktop's built-in one-token connectivity check, never chat traffic."""
    data = json.loads(raw)
    for item in json.loads(body)['data']:
        for text in ('a', '.'):
            allowed = dict(model=item['id'], max_tokens=1, messages=[dict(role='user', content=text)])
            if data == allowed and type(data['max_tokens']) is int:
                return json.dumps(allowed).encode()
    raise ValueError('Not a connectivity check')


def sample_png():
    def chunk(name, data):
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))
    pixels = (b'\0' + b'\x18\x36\x98' * 64) * 64
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 64, 64, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


class Chat:
    """Only send the known synthetic turn. Never forward titles, tools, history or system context."""
    def __init__(self):
        self.prompt = 'test ' + secrets.token_hex(6) + ' reply only ok'
        self.image = sample_png()
        self.attempted = threading.Lock()
        self.done = threading.Event()

    def message(self, raw, body):
        data = json.loads(raw)
        if data.get('stream') is not True:
            raise ValueError('Not an interactive request')
        image = dict(type='image', source=dict(type='base64', media_type='image/png',
                     data=base64.b64encode(self.image).decode()))
        for msg in data['messages']:
            parts = msg.get('content')
            if (msg.get('role') == 'user' and isinstance(parts, list) and image in parts
                    and any(part.get('type') == 'text' and part.get('text', '').strip() == self.prompt
                            for part in parts)):
                break
        else:
            raise ValueError('Missing synthetic turn')
        catalog = json.loads(body)['data']
        model = next((item['id'] for item in catalog if item['id'] == data.get('model')), catalog[0]['id'])
        turn = dict(role='user', content=[image, dict(type='text', text=self.prompt)])
        return json.dumps(dict(model=model, max_tokens=32, stream=False, messages=[turn])).encode()

    def events(self, reply):
        # Desktop expects SSE. The single upstream answer is read and checked before delivery.
        text = ''.join(item['text'] for item in reply['content'] if item.get('type') == 'text').strip()
        if not re.fullmatch(r'(?i)ok[.!]?', text):
            raise ValueError('Unexpected chat response')
        start = dict(type='message', id=reply['id'], model=reply['model'], role='assistant',
                     content=[], stop_reason=None, stop_sequence=None, usage=reply['usage'])
        events = [
            dict(type='message_start', message=start),
            dict(type='content_block_start', index=0, content_block=dict(type='text', text='')),
            dict(type='content_block_delta', index=0, delta=dict(type='text_delta', text=text)),
            dict(type='content_block_stop', index=0),
            dict(type='message_delta', delta=dict(stop_reason='end_turn', stop_sequence=None),
                 usage=dict(output_tokens=reply['usage']['output_tokens'])),
            dict(type='message_stop')]
        return ''.join('event: %s\ndata: %s\n\n' % (e['type'], json.dumps(e)) for e in events).encode()


class TextTurn(Chat):
    """Identify this run's interactive turn. Only its model index leaves the VM."""
    def __init__(self, prompt, relay):
        super().__init__()
        if not re.fullmatch('test [0-9a-f]{6} reply only ok', prompt):
            raise ValueError('Invalid synthetic turn')
        self.prompt = prompt
        self.relay = relay

    def message(self, raw, body):
        data = json.loads(raw)
        messages = data.get('messages')
        if data.get('stream') is not True or not isinstance(messages, list) or not messages:
            raise ValueError('Not an interactive turn')
        last = messages[-1]
        parts = last.get('content')
        if isinstance(parts, str):
            parts = [dict(type='text', text=parts)]
        # Desktop also requests titles and summaries that quote the prompt.
        # Require an exact block in the last user turn, never a substring.
        if (last.get('role') != 'user' or not isinstance(parts, list)
                or any(p.get('type') != 'text' for p in parts)
                or sum(p.get('text', '').strip() == self.prompt for p in parts) != 1):
            raise ValueError('Missing exact text-only turn')
        models = json.loads(body)['data']
        return next((i for i, model in enumerate(models) if model['id'] == data.get('model')), 0)


@contextmanager
def profile(url, token, parent=Path('/home/claude/.local/state')):
    """One persistent test profile. Session-specific endpoints never contain the upstream key."""
    import fcntl
    root = parent / 'claude-wsl-gateway-tests'
    root.mkdir(mode=0o700, exist_ok=True, parents=True)

    def private(path):
        if path.resolve(strict=True) != path or path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077:
            raise ValueError('Unsafe profile')

    private(root)
    with os.fdopen(os.open(root / 'session.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('CW_PROFILE_BUSY', flush=True)
            raise SystemExit(2)
        configure(root, url, token)
        yield root


def configure(root, url, token, extra=None):
    library = root / 'Claude-3p/configLibrary'
    settings = [root / 'Claude', library.parent] + ([extra] if extra else [])
    for path in [*settings, library]:
        path.mkdir(mode=0o700, exist_ok=True)
        if path.resolve() != path:
            raise ValueError('Unsafe settings path')
        if os.name != 'nt' and (path.stat().st_uid != os.geteuid() or path.stat().st_mode & 0o077):
            raise ValueError('Unsafe owner or permissions')

    def save(path, data):
        tmp = path.with_suffix('.' + uuid.uuid4().hex)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as handle:
            json.dump(data, handle)
        tmp.replace(path)

    for directory in settings:
        path = directory / 'claude_desktop_config.json'
        if path.is_symlink():
            raise ValueError('Unsafe settings')
        config = json.loads(path.read_bytes()) if path.exists() else {}
        save(path, {**config, 'deploymentMode': '3p'})
    ident = '9e16673e-721b-40b0-abbb-a3584fff9edd'
    save(library / '_meta.json', dict(entries=[dict(id=ident, name='Claude-WSL Test')], appliedId=ident))
    save(library / (ident + '.json'), dict(inferenceProvider='gateway', inferenceGatewayBaseUrl=url,
         inferenceGatewayAuthScheme='bearer', inferenceGatewayApiKey=token, disableDeploymentModeChooser=True))


@contextmanager
def catalog(body, marker, auth=None, *, windows=False, chat=None, relay=None):
    """Offer real models and at most one connection probe and one opted-in test turn."""
    token = secrets.token_hex(24)
    seen = threading.Event()
    sent = threading.Event()
    once = threading.Lock()

    class Catalog(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def valid(self, path):
            return self.path.partition('?')[0] == path and self.headers.get('Authorization') == 'Bearer ' + token

        def respond(self, data, mime='application/json'):
            self.send_response(200)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            # Desktop appends pagination parameters. Never relay them upstream.
            if not self.valid('/v1/models'):
                return self.send_error(403)
            self.respond(body)
            seen.set()
            if auth is None:
                marker.touch()

        def do_POST(self):
            if not self.valid('/v1/messages') or not auth:
                return self.send_error(403)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= (1048576 if chat else 1024) or self.headers.get('Transfer-Encoding'):
                    return self.send_error(400)
                self.connection.settimeout(3)
                raw = self.rfile.read(size)
                if chat and sent.is_set():
                    message = chat.message(raw, body)
                    return self.chat_reply(message)
                message = probe(raw, body)
            except (ValueError, OSError, RecursionError, TypeError, KeyError, AttributeError):
                return self.send_error(400)
            if not once.acquire(blocking=False):
                return self.send_error(409)
            try:
                reply = relay(message) if relay else request(*auth, message=message, windows=windows)
                if (reply.get('type') != 'message' or reply.get('role') != 'assistant'
                        or not isinstance(reply.get('content'), list)):
                    return self.send_error(502)
                data = json.dumps(reply).encode()
                if auth[2].encode() in data:
                    return self.send_error(502)
                self.respond(data)
                sent.set()
                marker.with_suffix('.probe').touch()
            except (SystemExit, OSError, ValueError, AttributeError, http.client.HTTPException):
                self.send_error(502)
            finally:
                marker.touch()

        def chat_reply(self, message):
            if not chat.attempted.acquire(blocking=False):
                return self.send_error(409)
            try:
                if isinstance(chat, TextTurn):
                    reply = chat.relay(message)
                else:
                    reply = request(*auth, message=message, windows=windows)
                data = chat.events(reply)
                if auth[2].encode() in data:
                    return self.send_error(502)
                self.respond(data, 'text/event-stream')
                chat.done.set()
                marker.with_suffix('.chat').touch()
            except (SystemExit, OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
                self.send_error(502)

    class PrivateServer(ThreadingHTTPServer):
        def handle_error(self, *args):
            pass  # Never log request details.

    with PrivateServer(('127.0.0.1', 0), Catalog) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield 'http://127.0.0.1:%d' % server.server_port, token, seen, sent
        finally:
            server.shutdown()
            worker.join()
