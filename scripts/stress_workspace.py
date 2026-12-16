"""Offline, randomized concurrency tests for the real AI OS HTTP interface.

Example: python3 -B scripts/stress_workspace.py --seed 154 --clients 8 --rounds 5
Uses temporary accounts and encrypted data, loopback only and fake providers.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from system import providers
from system.__main__ import WorkspaceServer
from system.engine import Engine
from system.helper_setup import HelperSetup
from system.local_agent import LocalAgent, OFFLINE


class LocalServer(WorkspaceServer):
    request_queue_size = 48


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def exercise(seed, clients, rounds):
    rng = random.Random(seed)
    calls, total, elapsed = [], [], []
    monitor = threading.Lock()

    def fake_chat(model, messages, *args, **kwargs):
        with monitor:
            calls.append((model, messages))
        return "Synthetic reply"

    def post(endpoint, body, allowed=(200,)):
        start = time.monotonic()
        con = HTTPConnection('127.0.0.1', server.server_port, timeout=25)
        try:
            con.request('POST', '/api/' + endpoint, json.dumps(body),
                        {'Content-Type': 'application/json', 'X-AIOS': 'workspace'})
            response = con.getresponse()
            data = json.loads(response.read())
            require(response.status in allowed, (endpoint, response.status, data))
            with monitor:
                total.append(response.status)
                elapsed.append(time.monotonic() - start)
            return response.status, data
        finally:
            con.close()

    def race(endpoint, payloads):
        wait = threading.Barrier(len(payloads), timeout=20)

        def send(body, delay):
            wait.wait()
            time.sleep(delay)
            return post(endpoint, body, (200, 400))
        futures = [pool.submit(send, data, rng.uniform(0, 0.015)) for data in payloads]
        return [f.result(timeout=40) for f in futures]

    def winner(responses):
        ok = [v for code, v in responses if code == 200]
        require(len(ok) == 1, ('expected one winner', len(ok)))
        return ok[0]

    def settle():
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with server.engine.lock:
                if not server.engine.active:
                    return
            time.sleep(.01)
        raise AssertionError("Tasks did not settle")

    with ExitStack() as stack:
        home = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="aios-race-")))
        stack.enter_context(patch.dict(os.environ, AIOS_GUEST='0', AIOS_KEY_DIR=str(home/'keys'),
                                      AIOS_OFFLINE='1', HOME=str(home)))
        stack.enter_context(patch.object(providers._http, 'open', side_effect=AssertionError('unexpected network call')))
        stack.enter_context(patch.object(providers, 'chat', side_effect=fake_chat))
        stack.enter_context(patch.object(providers, 'inventory', return_value={
            'online': True, 'models': [], 'cloud': ['openai']}))
        stack.enter_context(patch('system.compute.hardware', return_value=dict(
            cpu_count=4, ram_total=8 << 30, ram_available=5 << 30,
            thermal='nominal', temp_c=None, source='synthetic')))
        server = stack.enter_context(LocalServer(0))
        server.engine = Engine(home/'workspace')
        stack.callback(lambda: server.engine.workflows.close())
        root = home / 'Agent'
        root.mkdir(mode=0o700)
        source = root / 'original.txt'
        source.write_bytes(b'Keep these exact bytes.\n')
        helper = HelperSetup(home)  # Not started: no download or local model.
        server.agent = LocalAgent(server.engine, helper, root)
        stack.callback(lambda: server.agent.close())
        thread = threading.Thread(target=server.serve_forever, args=(.02,), daemon=True)
        thread.start()
        stack.callback(thread.join, 2)
        stack.callback(server.shutdown)
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=clients))
        preferences = post('settings', {'cloud': 'ask'})[1]
        for i in range(rounds):
            marker = 'private-note-%032x' % rng.getrandbits(128)
            # Even when every client sees the same file action, one approval
            # may execute it. Neither planning nor a losing click may write.
            destination = root / ('copy%d.txt' % i)
            plan = dict(model=OFFLINE, goal='Copy original.txt to ' + destination.name)
            review = winner(race('agent/plan', [plan] * clients))['turn']
            require(review['phase'] == 'review' and review['tool'] == 'file_copy', 'agent review missing')
            require(not destination.exists(), 'agent acted without approval')
            click = dict(id=review['id'])
            done = winner(race('agent/approve', [click] * clients))['turn']
            require(done['phase'] == 'done' and done['outcome'] == 'complete', 'agent copy did not finish')
            require(source.read_bytes() == destination.read_bytes() == b'Keep these exact bytes.\n', 'bad copy')
            post('agent/approve', click, (400,))
            post('agent/cancel', dict(id=done['id']))
            # A one-use selection can be claimed by only one tab. It must
            # never become an imported attachment or part of a provider call.
            handoff = dict(text=marker, files=[dict(name='draft.txt', text=marker)])
            ticket = post('handoff', handoff)[1]
            require(winner(race('handoff/take', [ticket] * clients)) == handoff, 'handoff changed')
            post('handoff/take', ticket, (400,))
            # Every contender proposes a different value from the current one,
            # so the first save must invalidate the shared revision.
            stream = not preferences['prefs']['stream']
            proposal = dict(stream=stream, revision=preferences['revision'])
            preferences = winner(race('settings', [proposal] * clients))
            require(preferences['prefs']['stream'] == stream, 'lost settings update')
            note = winner(race('memory/save', [dict(version=i, text=marker+str(n), enabled=True)
                                                for n in range(clients)]))
            require(note['version'] == i + 1 and note == post('memory/get', {})[1], 'context race')
            item = dict(name='demo-%s.txt' % i, content='sapphire sample Δ\n' * rng.randrange(1, 105))
            selection = dict(items=[item], request_id='%032x' % rng.getrandbits(128))
            replay = dict(selection, replay_only=True)
            post('upload-many', replay, (400,))
            uploads = race('upload-many', [selection] * clients)
            fid = uploads[0][1]['ids'][0]
            require(all(code == 200 and result['ids'] == [fid] for code, result in uploads), 'import split')
            require(sum(bool(data.get('replayed')) for _, data in uploads) == clients - 1, 'duplicate import')
            changed = dict(selection, items=[dict(item, content='different text')])
            post('upload-many', changed, (400,))
            intent = dict(prompt='sapphire', model='search', files=[fid], request_id='%032x' % rng.getrandbits(128))
            refs = race('submit', [intent] * clients)
            require(all(x == refs[0] and x[0] == 200 for x in refs), 'receipt split')
            ref = refs[0][1]
            settle()
            query = dict(chat=ref['chat'], expected_last_turn=ref['id'], model='search', files=[fid])
            competing = race('submit', [dict(query, prompt='sapphire '+str(n)) for n in range(clients)])
            winner(competing)
            settle()
            transcript = post('sync', {'chat': ref['chat']})[1]
            require(len(transcript['turns']) == 2 and all(t['status'] == 'done' and 'sapphire' in t['answer']
                                                         for t in transcript['turns']), 'transcript fork')
            require(marker not in json.dumps(transcript), 'private note in sync')
            require(transcript['state']['prefs_revision'] == preferences['revision'], 'settings cursor changed')
            # Turning off cloud compute must retire an outstanding review and
            # decline every late approval, even if the user re-enables it.
            paused = post('submit', dict(model='openai', prompt='Do not send'))[1]
            preview = post('review', dict(id=paused['id']))[1]
            stale = dict(id=paused['id'], digest=preview['digest'])
            disabled = post('settings', dict(cloud='off', revision=preferences['revision']))[1]
            preferences = post('settings', dict(cloud='ask', revision=disabled['revision']))[1]
            require(all(code == 400 for code, _ in race('approve', [stale] * clients)), 'revoked approval ran')
            require(len(calls) == i, 'cloud ran after consent revoked')
            remote = post('submit', dict(model='openai', prompt='Check only this text '+str(i)))[1]
            key = {'id': remote['id']}
            previews = race('review', [key]*clients)
            require(all(code == 200 for code, _ in previews), 'preview unavailable')
            require(len(calls) == i, 'cloud ran before approval')
            # Only the latest preview is valid. A stale approval arriving
            # first invalidates the preview and requires a fresh review.
            responses = race('approve', [dict(key, digest=d['digest']) for _, d in previews])
            granted = sum(status == 200 for status, _ in responses)
            require(granted <= 1, 'multiple approvals')
            if not granted:
                require(len(calls) == i, 'cloud call without a matching approval')
                latest = post('review', key)[1]
                winner(race('approve', [dict(key, digest=latest['digest'])] * clients))
            settle()
            require(len(calls) == i+1 and marker not in json.dumps(calls[-1]), 'cloud approval count or scope')
            server.agent.close()
            server.engine.workflows.close()
            server.engine = Engine(home/'workspace')
            server.agent = LocalAgent(server.engine, helper, root)
            post('agent/approve', click, (400,))
            require(post('upload-many', replay)[1] == dict(ids=[fid], replayed=True), 'import restart replay')
            require(post('submit', intent)[1] == ref, 'restart replay')
            require(post('memory/get', {})[1] == note, 'restart lost context')
            require(post('sync', {})[1]['state']['prefs'] == preferences['prefs'], 'restart lost settings')
            require(marker.encode() not in server.engine.store.db.read_bytes(), 'note found in saved bytes')
            post('delete', dict(kind='chat', id=ref['chat']))
            code, error = post('submit', dict(query, prompt='late'), (400,))
            require(error.get('code') == 'stale_turn', 'deleted chat resurrected')
            post('delete', dict(kind='file', id=fid))
            post('upload-many', replay, (400,))
            require(not post('sync', {})[1]['state']['files'], 'deleted or duplicate file remains')
    return dict(requests=len(total), expected_rejections=total.count(400), clients=clients, rounds=rounds,
                mocked_cloud_calls=len(calls), p95_ms=round(1000 * sorted(elapsed)[int(.95*len(elapsed))], 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed', type=int, default=154)
    parser.add_argument('--clients', type=int, default=8, choices=range(2, 25))
    parser.add_argument('--rounds', type=int, default=5, choices=range(1, 101))
    options = parser.parse_args()
    print(json.dumps(exercise(options.seed, options.clients, options.rounds)))
