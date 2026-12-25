"""The audit log: who changed what through the admin API or CLI, refused attempts included.

:func:`.recorder.perform` runs a change and records it; :mod:`.retention` drops the old rows.
"""
