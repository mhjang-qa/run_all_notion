"""Encrypt private source snapshots before putting them in a GitHub Actions cache.

Only allowlisted successful source files are restored. The cache is authenticated
before decryption. Existing server-side NOTION_TOKEN is never written to disk.
"""
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / '.dashboard-cache' / 'sources.enc'
DATA = ROOT / 'Bug_Dashboard' / 'data'
FILES = ('defects.json', 'reports-한패스.json', 'reports-GoHanpass.json', 'qa_tasks.json', 'qa_quality.json')


def secret(label):
    token = os.environ.get('NOTION_TOKEN', '')
    if not token:
        raise ValueError('missing secret')
    return hmac.new(token.encode(), label, hashlib.sha256).digest()


def crypt(data, decrypt=False):
    env = {**os.environ, 'QA_CACHE_PASSWORD': secret(b'qa-cache-encryption-v1').hex()}
    args = ['openssl', 'enc', '-aes-256-cbc', '-pbkdf2', '-iter', '200000', '-salt', '-pass', 'env:QA_CACHE_PASSWORD']
    result = subprocess.run(args + (['-d'] if decrypt else []), input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
    if result.returncode:
        raise ValueError('cache encryption/decryption failed')
    return result.stdout


def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def save():
    snapshots = {}
    for name in FILES:
        path = DATA / name
        if path.is_file():
            value = json.loads(path.read_text())
            if value.get('status') == 'ok' and isinstance(value.get('data'), (list, dict)):
                snapshots[name] = value
    if not snapshots:
        print('[dashboard-cache] no successful snapshots; cache not replaced')
        return
    ciphertext = crypt(json.dumps(snapshots, ensure_ascii=False).encode())
    signature = hmac.new(secret(b'qa-cache-authentication-v1'), ciphertext, hashlib.sha256).digest()
    atomic(CACHE, b'QAC1' + signature + ciphertext)
    print(f'[dashboard-cache] encrypted sources={len(snapshots)}')


def restore():
    if not CACHE.is_file():
        print('[dashboard-cache] cold start'); return
    try:
        data = CACHE.read_bytes()
        if len(data) > 100 * 1024 * 1024 or data[:4] != b'QAC1':
            raise ValueError('invalid cache')
        expected = hmac.new(secret(b'qa-cache-authentication-v1'), data[36:], hashlib.sha256).digest()
        if not hmac.compare_digest(data[4:36], expected):
            raise ValueError('cache authentication failed')
        snapshots = json.loads(crypt(data[36:], decrypt=True))
        if not isinstance(snapshots, dict):raise ValueError('invalid snapshots')
        for name, value in snapshots.items():
            if name not in FILES or not isinstance(value, dict) or value.get('status') != 'ok' or not isinstance(value.get('data'), (list, dict)):
                raise ValueError('invalid source')
        for name, value in snapshots.items():
            atomic(DATA / name, json.dumps(value, ensure_ascii=False).encode())
        print(f'[dashboard-cache] restored sources={len(snapshots)}')
    except (ValueError, OSError, subprocess.SubprocessError):
        print('[dashboard-cache] cache unavailable; recollect using API')


if __name__ == '__main__':
    if sys.argv[1:] == ['save']:save()
    elif sys.argv[1:] == ['restore']:restore()
    else:raise SystemExit('Usage: dashboard_cache.py save|restore')
