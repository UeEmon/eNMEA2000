"""app/accounts.py: password hashes, names, the command line."""
import io
from app import accounts


def test_password_hash_round_trip():
    stored = accounts.hash_password('correct horse battery')
    assert stored.startswith('scrypt$') and 'correct' not in stored
    assert accounts.verify_password(stored, 'correct horse battery')
    assert not accounts.verify_password(stored, 'correct horse batterx')
    assert not accounts.verify_password('garbage', 'x') and not accounts.verify_password('md5$1$2$3$4$5', 'x')
    assert accounts.hash_password('same password') != accounts.hash_password('same password')   # salted


def test_names_passwords_and_versions():
    accounts.check_name('ops.admin-1')
    for bad in ('', 'a' * 33, 'with space', 'a:b', accounts.TOKEN_USER):
        try:
            accounts.check_name(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    try:
        accounts.check_password('short')
        raise AssertionError
    except ValueError:
        pass
    a = {'password_hash': 'h', 'role': 'user', 'disabled': False}
    assert accounts.version(a) != accounts.version({**a, 'role': 'admin'}) != accounts.version({**a, 'disabled': True})


def test_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('DATABASE_URL', f'sqlite:///{tmp_path}/a.db')
    monkeypatch.setattr('sys.stdin', io.StringIO('a-long-password\n'))
    assert accounts.main(['set', 'ops', '--role', 'admin', '--password-stdin']) == 0
    assert 'a-long-password' not in capsys.readouterr().out
    assert accounts.main(['set', 'viewer']) == 0
    assert 'パスワード（この表示のみ）' in capsys.readouterr().out
    accounts.main(['list'])
    out = capsys.readouterr().out
    assert 'ops' in out and '管理者' in out and 'viewer' in out and '利用者' in out
    monkeypatch.setattr('sys.stdin', io.StringIO('short\n'))
    assert accounts.main(['set', 'x', '--password-stdin']) == 2
    assert accounts.main(['remove', 'viewer']) == 0 and accounts.main(['remove', 'viewer']) == 1
    from app.store import Store
    stored = Store(f'sqlite:///{tmp_path}/a.db').account('ops')
    assert stored['role'] == 'admin' and accounts.verify_password(stored['password_hash'], 'a-long-password')
