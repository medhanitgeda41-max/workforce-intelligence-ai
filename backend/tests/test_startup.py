"""Start-up behaviour when the database refuses logins."""
import psycopg
import pytest

from app import db


def failing(monkeypatch, errors):
    real, calls = psycopg.connect, []
    def connect(*a, **k):
        calls.append(1)
        if errors:
            raise psycopg.OperationalError(errors.pop(0))
        return real(*a, **k)
    monkeypatch.setattr(psycopg, "connect", connect)
    return calls


def test_waits_out_a_temporary_login_block(monkeypatch):
    calls = failing(monkeypatch, ["FATAL: (ECIRCUITBREAKER) too many authentication failures"] * 2)
    db.first_connection(wait_seconds=0).close()
    assert len(calls) == 3


def test_a_wrong_password_is_tried_once(monkeypatch):
    calls = failing(monkeypatch, ['FATAL: password authentication failed for user "postgres"'] * 5)
    with pytest.raises(RuntimeError, match="rejected the password"):
        db.first_connection(wait_seconds=0)
    assert len(calls) == 1
