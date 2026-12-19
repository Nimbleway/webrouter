"""Gateway administration: the first admin key, and named virtual keys with budgets and usage.

:mod:`.command` is the ``webrouter-gateway admin`` CLI, which writes to the database directly;
:mod:`.app` is the ``/admin/v1`` REST API, served only on the admin listener. Both call
:mod:`.operations`, so they behave the same.
"""
