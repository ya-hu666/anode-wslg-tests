"""Opt-in end-to-end checks. Only talk to the workspace's guarded stdio MCP."""
import argparse
import asyncio
import base64
import io
import json
import os
from pathlib import Path
import sys
import time

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import runner
from runner import require


baseline = runner.baseline


class Guard:
    def __init__(self, client):
        self.client = client

    async def call(self, name, **args):
        result = await self.client.call_tool(name, args)
        if result.isError:
            detail = next((c.text[:240] for c in result.content if c.type == 'text'
                           and c.text.startswith(name + ' stopped at ')), 'observe before any new input')
            raise RuntimeError(f'{name} failed: {detail}')
        if name == 'seat_screenshot':
            part, = [c for c in result.content if c.type == 'image']
            with Image.open(io.BytesIO(base64.b64decode(part.data, validate=True))) as image:
                require(image.size == (1440, 900), 'Wrong hidden desktop dimensions')
                image.load()
                require(any(lo != hi for lo, hi in image.convert('RGB').getextrema()), 'Blank screenshot')
                return image.size
        if result.structuredContent is not None:
            return result.structuredContent
        for part in result.content:
            if part.type == 'text':
                try:
                    return json.loads(part.text)
                except ValueError:
                    return part.text
        return None

    async def run(self, options, exercise):
        require(not (await self.call('debug_status'))['active'], 'Already active')
        expected = None
        if options['mode'] == 'wslg':
            root = (HERE.parents[1] / options['checkout']).resolve(strict=True)
            require(root.parent == HERE.parents[1] and root.name == options['checkout'], 'Invalid checkout')
            expected = runner.digest(root / 'outputs/Desktop-Drop.cs')
        failure = None
        try:
            while True:
                s = self.state = await self.call('debug_start', **options)
                if s.get('active'):
                    break
                require(s.get('state') == 'queued', 'Unexpected admission result')
                print('Waiting at position', s['position'], flush=True)
                while True:
                    status = await self.call('debug_wait', seconds=120)
                    if status['state'] == 'ready':
                        break
                    require(status.get('position'), 'Ticket expired or cancelled')
                if expected:
                    require(runner.digest(root / 'outputs/Desktop-Drop.cs') == expected,
                            'Checkout changed while queued')
            require(s['hidden'] and s['session'] != s['parent'] and s['mode'] == options['mode']
                    and (not expected or (s['desktopDropSHA256'] == expected and
                                           s['checkout'] == options['checkout'])), 'Wrong test desktop or sources')
            print('start', s['session'], expected or 'desktop', flush=True)
            await exercise(self)
        except RuntimeError as exc:
            failure = exc
            raise
        finally:
            stopped = await self.call('debug_stop')
            if stopped.get('position'):
                await self.call('debug_cancel')
            print('stop', stopped, flush=True)
            if stopped['active'] or 'unconfirmed' in stopped['state']:
                raise RuntimeError(f'{failure or "Workflow ended"}. Guard cleanup incomplete') from failure
            if stopped.get('cause') == 'egress':
                raise RuntimeError(f'{failure or "Workflow ended"}. Egress monitor stopped the workflow') from failure


async def inspect_folder(g):
    windows = (await g.call('seat_windows'))['windows']
    folder, = [w for w in windows if w['className'] == 'CabinetWClass' and w['title'].startswith('cw')]
    view = await g.call('seat_observe', windowId=folder['windowId'], includeScreenshot=False)
    require(view['window']['pid'] == folder['pid'] and view['elements'], 'Folder not observed')
    # Read-only lifecycle probe. No pixel input depends on screen capture.
    print('Explorer observed', len(view['elements']), flush=True)


async def idle(g):
    await inspect_folder(g)
    # Status does not extend the idle deadline.
    await asyncio.sleep((await g.call('debug_status'))['idleSecondsLeft'] + 4)
    state = await g.call('debug_status')
    require(not state['active'] and state.get('cause') == 'idle', 'Unexpected idle outcome')


async def capture(g):
    await inspect_folder(g)
    print('seat image', await g.call('seat_screenshot', format='png', maxWidth=1440), flush=True)


def clients(state, windows):
    def find(pid, kind, title=None):
        found = [w for w in windows if w['pid'] == pid and w['className'].startswith(kind)
                 and w['enabled'] and not w['minimized'] and (title is None or w['title'] == title)]
        require(len(found) == 1, 'Missing or ambiguous ' + kind)
        return found[0]
    return (find(state['windowsClaude'], 'Chrome_WidgetWin'),
            find(state['renderer'], 'RAIL_WINDOW', 'Claude (Claude-WSL)'))


async def observe_client(g, expected):
    # Some native versions omit the ID inside the UIA snapshot. Bind the
    # request to one ID and check that same unique client on both sides.
    async def verify():
        pair = clients(g.state, (await g.call('seat_windows'))['windows'])
        require(any(w['windowId'] == expected['windowId'] and w['pid'] == expected['pid']
                    and w['className'] == expected['className'] for w in pair), 'Client replaced')
    await verify()
    view = await g.call('seat_observe', windowId=expected['windowId'], includeScreenshot=False)
    require(view['window']['pid'] == expected['pid'], 'Snapshot process changed')
    for obj in (view, view['window']):
        if 'windowId' in obj:
            require(obj['windowId'] == expected['windowId'], 'Snapshot window changed')
    await verify()
    return view


def focused_editor(tree):
    require(tree.get('state') == 'observed' and not tree['errors'] and not tree['truncated'],
            'Incomplete AT-SPI snapshot')
    fields = [e for e in tree['elements'] if e['focused'] and e['editable'] and e['showing']]
    require(len(fields) == 1, 'Missing or ambiguous focused editor')
    field = fields[0]
    require('text' in field and 'caret' in field and not field.get('partial'), 'Unreadable editor')
    return field


async def foreground(g, expected):
    windows = (await g.call('seat_windows'))['windows']
    active = [w for w in windows if w['foreground']]
    require(len(active) == 1 and active[0]['enabled'] and not active[0]['minimized']
            and all(active[0][k] == expected[k] for k in ('windowId', 'pid', 'className', 'title')),
            'Foreground changed')


async def compare(g):
    await capture(g)
    initial = clients(g.state, (await g.call('seat_windows'))['windows'])
    for w in initial:
        view = await observe_client(g, w)
        print(w['className'], 'UIA nodes', len(view['elements']), flush=True)
    tree = await g.call('debug_guest', kind='observe')
    status = tree.get('state')
    if status in ('app unavailable', 'no application tree', 'tree unavailable',
                  'observer unavailable', 'observation too large'):
        raise RuntimeError('AT-SPI: ' + status)
    require(status == 'observed' and tree.get('elements'), 'No AT-SPI tree')
    print('AT-SPI nodes', len(tree['elements']), 'errors', tree['errors'], 'truncated', tree['truncated'],
          'focused', sum(e['focused'] for e in tree['elements']), flush=True)
    require((await g.call('debug_guest', kind='hashes'))['count'] == 0, 'Unexpected imports')
    current = clients(g.state, (await g.call('seat_windows'))['windows'])
    require([w['windowId'] for w in initial] == [w['windowId'] for w in current], 'Client replaced')


async def main(scenario, checkout=None):
    env = {k: os.environ[k] for k in ('ProgramFiles', 'COMPUTERNAME', 'USERDOMAIN', 'ComSpec', 'WINDIR',
                                      'LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'TEMP', 'TMP', 'SystemRoot')
           if k in os.environ}
    params = StdioServerParameters(command=sys.executable, args=['-IBu', str(HERE / 'guard_mcp.py')], env=env)
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        g = Guard(client)
        if scenario == 'handoff':
            from handoff import handoff
            return await handoff(g, params)
        if scenario in ('compare', 'dialog', 'draft', 'ime'):
            from interactions import dialog_edit, draft, ime
            await g.run(dict(mode='wslg', checkout=checkout, compare=True, accessibility=True, ime=scenario == 'ime'),
                        {'dialog': dialog_edit, 'draft': draft, 'ime': ime, 'compare': compare}[scenario])
        elif scenario == 'capture':
            await g.run(dict(mode='desktop'), capture)
        else:
            await g.run(dict(mode='desktop'), idle if scenario == 'idle' else inspect_folder)
            await g.run(dict(mode='desktop'), inspect_folder)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('scenario', choices=('reopen', 'idle', 'capture', 'compare', 'handoff', 'dialog', 'draft', 'ime'))
    parser.add_argument('--checkout')
    args = parser.parse_args()
    if (args.scenario in ('compare', 'dialog', 'draft', 'ime')) != bool(args.checkout):
        parser.error('Specify --checkout for compare, dialog, draft and ime only')
    asyncio.run(main(args.scenario, args.checkout))
