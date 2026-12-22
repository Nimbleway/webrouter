"""The Gateway's Alembic revisions: one straight line, one head.

Adding a revision:

1. Rebase onto the latest head first. Two revisions with the same parent fail
   ``tests/gateway/storage/test_migrations.py``, which allows one head and no branches.
2. Name the file ``v<NNNN>_<what>.py`` with ``revision = "<NNNN>"``, the next number, and
   ``down_revision`` the current head.
3. Add before you remove: a new table or a nullable column keeps the previous release working.
   Remove or tighten only a release later, and then raise ``min_app_version``.
4. End ``upgrade()`` with ``stamp(op.get_bind(), <NNNN>, "<min app version>")``, and set
   ``SCHEMA_VERSION`` in ``storage/compat.py`` to ``<NNNN>``.
5. Mirror the tables in ``storage/models/``; the tests compare the two on SQLite and PostgreSQL.
"""
