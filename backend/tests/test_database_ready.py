"""Any test may be the first on its worker, so the database must already exist."""
import os

import pytest


def test_the_schema_exists_without_an_earlier_test():
    if os.environ.get("OMNIVOICE_DATA_DIR") != os.environ.get("_OMNIVOICE_TEST_AUTO_DATA_DIR"):
        pytest.skip("only a data dir the suite made itself is prepared")
    from core.db import db_conn

    with db_conn() as conn:
        assert conn.execute("SELECT COUNT(*) FROM voice_profiles").fetchone() is not None
