"""Real, read-only handoff. Use only with the workspace's guarded stdio server."""
import asyncio
import time

from workflows import ClientSession, Guard, capture, inspect_folder, require, stdio_client


async def handoff(g, params):
    async with stdio_client(params) as pipes, ClientSession(*pipes) as other:
        await other.initialize()
        peer = Guard(other)

        async def queued(owner):
            require(not (await peer.call('debug_status'))['active'], 'Unexpected session')
            state = await peer.call('debug_start', mode='desktop')
            require(state['state'] == 'queued', 'Expected automatic queue')
            print('Second connection queued', state['position'], flush=True)
            await inspect_folder(owner)
            start = time.monotonic()
            previous = owner.state['leaseSecondsLeft']
            renewals = 0
            while True:
                state = await peer.call('debug_wait', seconds=90)
                status = await owner.call('debug_status')
                elapsed = int(time.monotonic() - start)
                print('elapsed', elapsed, 'lease', status.get('leaseSecondsLeft'),
                      'idle', status.get('idleSecondsLeft'), 'peer', state['state'], flush=True)
                if not status['active']:
                    require(status['cause'] == 'idle' and status['cleanupConfirmed']
                            and elapsed >= 895, 'Unexpected release')
                    break
                require(state['state'] == 'queued', 'Concurrent admission')
                require(status['session'] == owner.state['session'], 'Unexpected session change')
                if status['leaseSecondsLeft'] > previous:
                    renewals += 1
                previous = status['leaseSecondsLeft']
            require(renewals >= 2, 'Expected at least two renewals')
        try:
            await g.run(dict(mode='desktop'), queued)
            await peer.run(dict(mode='desktop'), capture)
        finally:
            await peer.call('debug_stop')
            await peer.call('debug_cancel')
