"""Accounts: administrators (管理者) and users (利用者).

Users see the received data, export it and keep the watchlist. Administrators also start and stop receiving,
delete data, change the retention, analyse files, open the system screen and manage accounts and receivers
(ADMIN_ONLY in app.main). Passwords are kept only as scrypt hashes. The setup token (APP_TOKEN) still signs in
as an administrator while TOKEN_LOGIN=on, so the first account can be made; production turns it off afterwards.

  python -m app.accounts set NAME --role admin|user [--password-stdin]   # without: a password is issued once
  python -m app.accounts list
  python -m app.accounts remove NAME
"""
import argparse
import base64
import hashlib
import hmac
import os
import re
import secrets
import sys

NAME_RE = re.compile(r'[A-Za-z0-9_.-]{1,32}')
ROLES = ('admin', 'user')
ROLE_LABEL = {'admin': '管理者', 'user': '利用者'}
MIN_PASSWORD = 10
TOKEN_USER = '(setup-token)'        # the name a setup-token sign-in gets; never a valid account name
SCRYPT = {'n': 2 ** 14, 'r': 8, 'p': 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **SCRYPT)
    return 'scrypt${n}${r}${p}${salt}${digest}'.format(**SCRYPT, salt=base64.b64encode(salt).decode(),
                                                        digest=base64.b64encode(digest).decode())


def verify_password(stored: str, password: str) -> bool:
    try:
        kind, n, r, p, salt, digest = stored.split('$')
        if kind != 'scrypt': return False
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), dklen=32, n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def check_name(name: str):
    if not NAME_RE.fullmatch(name or ''):
        raise ValueError('アカウント名は英数字・_・.・- の32文字以内です')


def check_password(password: str):
    if len(password or '') < MIN_PASSWORD:
        raise ValueError(f'パスワードは{MIN_PASSWORD}文字以上にしてください')


def version(account: dict) -> str:
    """Changes when the password, role or state changes, so earlier sessions of the account stop working."""
    return hashlib.sha256(f"{account['password_hash']}|{account['role']}|{account['disabled']}".encode()).hexdigest()[:12]


def main(argv=None):
    from .store import Store
    p = argparse.ArgumentParser(prog='python -m app.accounts', description='管理者・利用者のアカウント')
    sub = p.add_subparsers(dest='command', required=True)
    add = sub.add_parser('set', help='作成または更新（パスワードを設定し直す）')
    add.add_argument('name')
    add.add_argument('--role', choices=ROLES, default='user')
    add.add_argument('--password-stdin', action='store_true', help='パスワードを標準入力から読む（指定しなければ発行して表示）')
    sub.add_parser('list', help='一覧')
    rm = sub.add_parser('remove', help='削除')
    rm.add_argument('name')
    args = p.parse_args(argv)
    store = Store(os.getenv('DATABASE_URL', 'sqlite:///data/nmea.db'))
    if args.command == 'list':
        for a in store.accounts():
            print(f"{a['name']:<32} {ROLE_LABEL[a['role']]:<6} {'停止中' if a['disabled'] else ''}")
        return 0
    if args.command == 'remove':
        if not store.delete_account(args.name):
            print(f'{args.name} はありません', file=sys.stderr)
            return 1
        print(f'{args.name} を削除しました')
        return 0
    password = sys.stdin.readline().rstrip('\r\n') if args.password_stdin else secrets.token_urlsafe(12)
    try:
        check_name(args.name)
        check_password(password)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    store.set_account(args.name, args.role, hash_password(password))
    print(f'{args.name} を{ROLE_LABEL[args.role]}として登録しました')
    if not args.password_stdin:
        print(f'パスワード（この表示のみ）: {password}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
