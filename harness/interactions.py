"""Guarded, local-only input checks. No Enter, clipboard, file opening or submission."""
import asyncio
from workflows import capture, clients, focused_editor, foreground, observe_client, require


async def windows(g):
    return (await g.call('seat_windows'))['windows']


def chooser(state, items):
    found = [w for w in items if w['pid'] == state['dialogHost'] and w['className'] == '#32770'
             and w['title'] == 'Claude Desktop · 打开']
    require(len(found) <= 1, 'Ambiguous chooser')
    return found[0] if found else None


async def activate(g, target):
    current, = [w for w in await windows(g) if w['windowId'] == target['windowId']
                and w['pid'] == target['pid'] and w['className'] == target['className']
                and w['title'] == target['title'] and w['enabled'] and not w['minimized']]
    if not current['foreground']:
        await g.call('seat_window', windowId=current['windowId'], action='focus')
        await asyncio.sleep(.4)
    await foreground(g, target)


async def editor(g, rail):
    tree = await g.call('debug_guest', kind='observe')
    field = focused_editor(tree)
    require(field['role'] == 'entry' and field['name'] == 'Write your prompt to Claude', 'Wrong editor')
    await foreground(g, rail)
    return tree, field


async def focus_clients(g):
    await capture(g)
    win, rail = clients(g.state, await windows(g))
    for target in (win, rail):
        await activate(g, target)
        view = await observe_client(g, target)
        await foreground(g, target)
        print('foreground', target['className'], len(view['elements']), flush=True)
    await g.call('seat_screenshot', format='png', maxWidth=1440)
    await editor(g, rail)
    return rail


async def file_field(g, dialog, expected):
    view = await g.call('seat_observe', windowId=dialog['windowId'], includeScreenshot=False,
                        maxDepth=18, maxElements=460, maxTextChars=20000)
    require(view['window']['pid'] == dialog['pid'], 'Dialog host changed')
    edits = [e for e in view['elements'] if e['role'] == 'Edit' and e['enabled'] and not e['offscreen']
             and e['name'].startswith(('文件名', 'File name'))]
    require(len(edits) == 1, 'Missing or ambiguous file name')
    item = edits[0]
    require(item.get('focused') is True and item.get('readOnly') is False
            and item.get('password') is False, 'Unexpected file field focus or permissions')
    # Anode v0.11.5 AccessibilityReader omits empty text and uses UTF-16 code units.
    used = sum(len(e.get(key, '').encode('utf-16-le')) // 2
               for e in view['elements'] for key in ('text', 'selectedText'))
    require(used < 20000 and not view.get('truncated'), 'Incomplete chooser text')
    require(item.get('text', item.get('value', '')) == expected, 'Unexpected file field text')
    await foreground(g, dialog)


async def dialog_edit(g):
    rail = await focus_clients(g)
    require(not chooser(g.state, await windows(g)), 'Chooser already open')
    require((await g.call('debug_guest', kind='hashes'))['count'] == 0, 'Unexpected imports')
    await editor(g, rail)
    await g.call('seat_key', keys='ctrl+u')
    for _ in range(10):
        await asyncio.sleep(.4)
        dialog = chooser(g.state, await windows(g))
        if dialog:
            break
    require(dialog is not None, 'No chooser after one shortcut')
    print('chooser initially foreground', dialog['foreground'], flush=True)
    await activate(g, dialog)
    await g.call('seat_screenshot', format='png', maxWidth=1440)
    await file_field(g, dialog, '')
    sample = '中文测试AB'
    await g.call('seat_type', text=sample, perCharMs=65)
    await file_field(g, dialog, sample)
    print('Unicode input verified', flush=True)
    await g.call('seat_key', keys='backspace')
    await file_field(g, dialog, sample[:-1])
    await g.call('seat_key', keys='esc')
    await asyncio.sleep(.6)
    require(not chooser(g.state, await windows(g)), 'Dialog still present')
    await activate(g, rail)
    await editor(g, rail)
    require((await g.call('debug_guest', kind='hashes'))['count'] == 0, 'Import after cancel')
    print('Backspace, cancel, return focus and zero imports verified', flush=True)


def paragraph(tree, field):
    lines = [e for e in tree['elements'] if e['parent'] == field['id'] and e['role'] == 'paragraph']
    require(len(lines) == 1, 'Expected a single draft paragraph')
    line = lines[0]
    require(not line.get('partial') and 'text' in line and 'caret' in line
            and len(line['text']) < 490, 'Incomplete draft paragraph')
    return line


async def draft(g, *, pinyin=False):
    rail = await focus_clients(g)

    async def read():
        line = paragraph(*await editor(g, rail))
        print('draft length', len(line['text']), 'caret', line['caret'],
              'selection', line.get('selection'), flush=True)
        return line

    before = await read()
    require(not before.get('selection'), 'Existing selection')
    original = before['text']
    await g.call('seat_key', keys='ctrl+end')
    end = await read()
    require(end['text'] == original and end['caret'] == len(original)
            and not end.get('selection'), 'Draft end not verified')
    sample = '你好' if pinyin else '测'
    if pinyin:
        tree, _ = await editor(g, rail)
        print('Initial input method', tree.get('inputMethod'), flush=True)
        require(tree.get('inputMethod') == 'keyboard-us', 'Expected English keyboard before IME switch')
        await g.call('seat_key', keys='ctrl+space')
        for key in ('n', 'i', 'h', 'a', 'o', 'space'):
            tree, _ = await editor(g, rail)
            require(tree.get('inputMethod') == 'pinyin', 'Pinyin not confirmed; no more keys')
            await g.call('seat_key', keys=key)
    else:
        await g.call('seat_type', text=sample, perCharMs=80)
    after = await read()
    require(after['text'] == original + sample and after['caret'] == len(original + sample)
            and not after.get('selection'), 'Unexpected draft input')
    if pinyin:
        await g.call('seat_key', keys='ctrl+space')
        require((await read())['text'] == after['text'], 'Draft changed on IME switch')
    await remove_suffix(g, read, original, sample)
    print('Draft Unicode, selection, deletion and original text verified', flush=True)


async def remove_suffix(g, read, original, sample):
    require(sample in ('测', '你好', 'nihao '), 'Not a synthetic suffix')
    after = await read()
    require(after['text'] == original + sample and not after.get('selection')
            and after['caret'] == len(after['text']), 'Draft changed before selection')
    for count in range(1, len(sample)+1):
        await g.call('seat_key', keys='shift+left')
        selected = await read()
        require(selected['text'] == after['text'] and selected.get('selection') == [len(after['text'])-count, len(after['text'])],
                'Wrong selection; no deletion attempted')
    await g.call('seat_key', keys='backspace')
    restored = await read()
    require(restored['text'] == original and not restored.get('selection'), 'Draft not restored')


async def ime(g):
    await draft(g, pinyin=True)
