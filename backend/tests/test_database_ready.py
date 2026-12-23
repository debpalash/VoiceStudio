"""Any test may be the first on its worker, so the database must already exist."""


def test_the_schema_exists_without_an_earlier_test():
    from core.db import db_conn

    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM voice_profiles").fetchone() is not None
