"""通过 HTTP 验证课程异步 API，并保存实际响应和下载哈希。"""
import argparse
import hashlib
import json
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', required=True)
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    log = []

    def call(method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = Request(args.url + path, data=data, method=method, headers={'Content-Type': 'application/json'})
        try:
            response = urlopen(request, timeout=30)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            headers = dict(response.headers)
            status = response.code
        log.append({'method': method, 'path': path, 'status': status, 'headers': headers,
                    'body': raw.decode(errors='replace'), 'time': time.time()})
        (args.out / 'http-log.json').write_text(json.dumps(log, indent=2))
        return status, raw, headers

    assert call('GET', '/health')[0] == 200
    body = {'idempotency_key': '241830149-' + str(time.time_ns()), 'input': json.loads(args.request.read_text())}
    (args.out / 'request.json').write_text(json.dumps(body, indent=2))
    code, raw, _ = call('POST', '/v1/jobs', body)
    assert code == 202
    job = json.loads(raw)['job_id']
    code, raw, _ = call('POST', '/v1/jobs', body)
    assert code == 202 and json.loads(raw)['job_id'] == job
    changed = dict(body, input=dict(body['input'], target='0' * 40))
    code, raw, _ = call('POST', '/v1/jobs', changed)
    assert code == 409 and json.loads(raw)['error'] == 'IDEMPOTENCY_CONFLICT'
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        code, raw, _ = call('GET', '/v1/jobs/' + job)
        state = json.loads(raw)
        if state['status'] in ('SUCCEEDED', 'FAILED', 'TIMED_OUT'):
            break
        time.sleep(2)
    assert state['status'] == 'SUCCEEDED', state
    code, raw, _ = call('GET', '/v1/jobs/' + job + '/artifacts')
    result = json.loads(raw)
    (args.out / 'result.json').write_bytes(raw)
    assert result['job_id'] == job
    downloaded = []
    for stage in result['stages']:
        name = stage['name'] + '.json'
        code, raw, _ = call('GET', '/v1/jobs/' + job + '/files/' + name)
        envelope = json.loads(raw)
        assert envelope['job_id'] == job and envelope['trace_id'] == result['trace_id']
        assert hashlib.sha256(raw).hexdigest() == stage['artifact']['sha256']
        expected = result['base_commit'] if stage['name'] == 'full-check' else result['target_commit']
        assert envelope['commit'] == expected
        (args.out / name).write_bytes(raw)
    for artifact in result['artifacts']:
        name = artifact['uri'].split('/', 3)[3]
        code, raw, headers = call('GET', '/v1/jobs/' + job + '/files/' + name)
        assert code == 200
        digest = hashlib.sha256(raw).hexdigest()
        assert digest == artifact['sha256'] == headers['X-Content-SHA256']
        assert len(raw) == artifact['bytes']
        downloaded.append({'path': name, 'sha256': digest, 'bytes': len(raw)})
    assert [s['name'] for s in result['stages']] == ['draft', 'full-check', 'incremental-check', 'repair', 'recheck']
    summary = {'passed': True, 'job_id': job, 'trace_id': result['trace_id'],
               'base_commit': result['base_commit'], 'target_commit': result['target_commit'],
               'request_sha256': hashlib.sha256(json.dumps(body['input'], sort_keys=True).encode()).hexdigest(),
               'downloaded_artifacts': downloaded}
    (args.out / 'verification.json').write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: v for k, v in summary.items() if k != 'downloaded_artifacts'}))


if __name__ == '__main__':
    main()
