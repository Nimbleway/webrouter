"""The audit log: who changed what through the admin API, the CLI or a member credential, refused attempts included.

:func:`.recorder.perform` runs a change and records it; :mod:`.log` reads the rows;
:mod:`.retention` drops the old ones.
"""
