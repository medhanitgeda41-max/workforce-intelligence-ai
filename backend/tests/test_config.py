"""The database address: forgiving about symbols, silent about secrets."""
import pytest
from psycopg.conninfo import conninfo_to_dict

from app.config import Settings, clean_database_url


@pytest.mark.parametrize("password", ["simple123", "ends%", "a@b#c/d:e?f", "100%25", "sp ace"])
def test_any_password_survives(password):
    raw = f" 'postgresql://postgres.ref:{password}@host.example:5432/postgres' "
    got = conninfo_to_dict(clean_database_url(raw))
    assert got["password"] == ("100%" if password == "100%25" else password)
    assert got["host"] == "host.example" and got["user"] == "postgres.ref"


def test_a_broken_address_never_shows_the_password():
    s = Settings(database_url="postgresql://user:Secret%zz")
    with pytest.raises(RuntimeError) as e:
        s.check()
    assert "Secret" not in str(e.value) and e.value.__suppress_context__


def test_placeholder_is_reported():
    s = Settings(environment="production", jwt_secret="x" * 40, cors_origins="https://a.example", database_url="postgresql://u:[YOUR-PASSWORD]@h.example:5432/postgres")
    with pytest.raises(RuntimeError, match="placeholder"):
        s.check()
