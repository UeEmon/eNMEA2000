"""Receivers (受信部) known to the main app, and how one introduces itself.

A receiver opens its TCP connection to the main app (NMEA 10111, AVR 10115) with one line

    $PENMR,<receiver id>,<token>*hh

and then sends sentences as before. The main app checks the token against the registered receiver, records
the data under the receiver's ID instead of the address and port, and never stores or relays the line itself.

RECEIVER_AUTH=off (default, as before): the line is optional; a connection without it, or with an unknown ID
or wrong token, is kept as an anonymous source (tcp:address:port).
RECEIVER_AUTH=required (production): only connections that introduce themselves with a registered ID and the
right token are read; UDP input is refused.

Receivers are registered on the main app (the token is shown once and only its hash is kept):

    docker compose exec app python -m app.receivers set ais-site1 --name 'AIS 第1受信所' [--simulated]
    docker compose exec -T app python -m app.receivers set adsb-sim --simulated --token-stdin < token.txt
    docker compose exec app python -m app.receivers list
    docker compose exec app python -m app.receivers remove ais-site1
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import os
import re
import secrets
import sys

ID_RE = re.compile(r'[A-Za-z0-9_-]{1,32}')
TOKEN_RE = re.compile(r'[A-Za-z0-9_-]{16,128}')
# $PENMR,<id>,<token>[,<flags>]*hh. Flag A: the receiver wants $PENMA,<lines received>*hh acknowledgements.
HELLO_RE = re.compile(r'^\$PENMR,([^,*]*),([^,*]*)(?:,([A-Z]*))?\*([0-9A-Fa-f]{2})\s*$')
KINDS = ('real', 'simulated')


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def checksum(body: str) -> str:
    value = 0
    for c in body:
        value ^= ord(c)
    return f'{value:02X}'


def hello_line(receiver_id: str, token: str, flags: str = '') -> str:
    body = f'PENMR,{receiver_id},{token}' + (f',{flags}' if flags else '')
    return f'${body}*{checksum(body)}'


def hello_flags(text: str) -> str:
    """The flags of a well-formed introduction ('' when none)."""
    match = HELLO_RE.match(text.strip())
    return (match.group(3) or '') if match and parse_hello(text) else ''


def ack_line(count: int) -> bytes:
    """The main app's acknowledgement: this many lines of the connection have been received (queued)."""
    body = f'PENMA,{count}'
    return f'${body}*{checksum(body)}\r\n'.encode()


def is_hello(text: str) -> bool:
    return text.lstrip().startswith('$PENMR,')


def parse_hello(text: str):
    """(receiver id, token) from the introduction line, or None when it is not a well-formed one."""
    match = HELLO_RE.match(text.strip())
    if not match:
        return None
    receiver_id, token, flags, given = match.groups()
    if checksum(f'PENMR,{receiver_id},{token}' + (f',{flags}' if flags is not None else '')) != given.upper():
        return None
    if not ID_RE.fullmatch(receiver_id) or not TOKEN_RE.fullmatch(token):
        return None
    return receiver_id, token


def verify(registry: dict, receiver_id: str, token: str):
    """The registered receiver when the token matches, else None."""
    known = registry.get(receiver_id)
    if not known or not hmac.compare_digest(known['token_hash'], token_hash(token)):
        return None
    return known


TAG_RE = re.compile(r'^\\([^\\*]*)\*([0-9A-Fa-f]{2})\\')


def split_tag(text: str):
    """(site receive time as UNIX seconds or None, the line without its NMEA 4.10 TAG block).

    Receivers put \\c:<UNIX seconds>*hh\\ in front of each sentence for the main app (time stamped where it was
    received, so lines kept during a line outage keep their own time). A block with a wrong checksum is removed
    but its time is not used. Milliseconds (c: above 1e11) are accepted too.
    """
    m = TAG_RE.match(text)
    if not m:
        return None, text
    rest = text[m.end():]
    if checksum(m.group(1)) != m.group(2).upper():
        return None, rest
    for field in m.group(1).split(','):
        key, _, value = field.partition(':')
        if key == 'c':
            try:
                at = float(value)
            except ValueError:
                return None, rest
            return (at / 1000 if at > 1e11 else at), rest
    return None, rest


def source_of(receiver_id: str) -> str:
    return f'rx:{receiver_id}'


def receiver_of(source: str | None) -> str | None:
    return source[3:] if source and source.startswith('rx:') else None


def main(argv=None):
    from .store import Store
    p = argparse.ArgumentParser(prog='python -m app.receivers', description='受信部の登録')
    sub = p.add_subparsers(dest='command', required=True)
    add = sub.add_parser('set', help='登録または更新（トークンを発行し直す）')
    add.add_argument('id')
    add.add_argument('--name', default='')
    add.add_argument('--simulated', action='store_true', help='模擬の受信部（地図で模擬として表示）')
    add.add_argument('--token-stdin', action='store_true', help='トークンを標準入力から読む（指定しなければ発行して表示）')
    sub.add_parser('list', help='一覧')
    rm = sub.add_parser('remove', help='削除')
    rm.add_argument('id')
    args = p.parse_args(argv)
    store = Store(os.getenv('DATABASE_URL', 'sqlite:///data/nmea.db'))
    if args.command == 'list':
        for r in store.receivers():
            print(f"{r['id']:<32} {r['kind']:<10} {r['name']}")
        return 0
    if args.command == 'remove':
        if not store.delete_receiver(args.id):
            print(f'{args.id} は登録されていません', file=sys.stderr)
            return 1
        print(f'{args.id} を削除しました')
        return 0
    if not ID_RE.fullmatch(args.id):
        print('IDは英数字・-・_ の32文字以内です', file=sys.stderr)
        return 2
    token = sys.stdin.readline().strip() if args.token_stdin else secrets.token_urlsafe(32)
    if not TOKEN_RE.fullmatch(token):
        print('トークンは英数字・-・_ の16〜128文字です', file=sys.stderr)
        return 2
    store.set_receiver(args.id, args.name or args.id, 'simulated' if args.simulated else 'real', token_hash(token))
    print(f'{args.id} を登録しました（{"模擬" if args.simulated else "実機"}）')
    if not args.token_stdin:
        print(f'受信部に設定するトークン（この表示のみ）: {token}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
