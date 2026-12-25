"""The audit log: who changed what through the admin API, the CLI or a member credential, refused attempts included.

:func:`.recorder.perform` runs a change and records it; :mod:`.retention` drops the old rows.
"""
