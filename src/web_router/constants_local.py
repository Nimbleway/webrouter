"""The local browser's profile storage and cleanup settings.

Kept apart from :mod:`web_router.constants`, so that file stops growing.
"""

from __future__ import annotations

LOCAL_SAVED_PROFILES_DIR = ".web-router-browser-profiles"
LOCAL_SAVED_PROFILE_LOCK_DIR = ".in-use"
MSG_LOCAL_PROFILE_CLOSE_FALLBACK = "Chromium did not close gracefully. The saved profile may be missing recent changes."
MSG_LOCAL_PROFILE_STOP_FAILED = "Could not stop Chromium. The local browser profile remains locked."

MSG_LOCAL_PROFILE_UNLOCK_FAILED = "Could not unlock the saved local browser profile."
MSG_LOCAL_PROFILE_OPT_IN = "Local browser profiles require both profile and persist_profile=True."
MSG_LOCAL_PROFILE_NAME = (
    "Use a local browser profile name of 1 to 64 lowercase ASCII letters, digits, "
    "hyphens or underscores, starting with a letter or digit and avoiding device names."
)
MSG_LOCAL_PROFILE_DIRECTORY = "Local browser profile directories must stay inside WebRouter-managed storage."
MSG_LOCAL_PROFILE_PERMISSIONS = "Local browser profile storage must be accessible only to its owner."
MSG_LOCAL_PROFILE_STORAGE = "Could not access WebRouter-managed local browser profile storage."
MSG_LOCAL_PROFILE_STALE_ENDPOINT = "Could not clear stale local browser connection information."
MSG_LOCAL_PROFILE_OWNER = "Could not record the local browser profile owner."

LOCAL_PROFILE_REMOVE_RETRIES = 10
"""How many more times a profile is removed after the first try finds the folder not yet empty."""

LOCAL_PROFILE_REMOVE_DELAY = 0.1
"""Seconds between those tries.

Chrome's helper processes -- the crash reporter, the GPU and network services -- can outlive the main one by a
moment and write into the profile while it is being removed, which fails with "Directory not empty". Ten tries a
tenth of a second apart give them a second to finish before the profile is reported left behind.
"""

MSG_LOCAL_PROFILE_IN_USE = "The local browser profile is already in use. Release its active session before retrying."
MSG_LOCAL_PROFILE_RECOVERY = (
    "The local browser profile is already in use or has a stale .in-use lock. "
    "Close the previous dedicated Chromium process using your operating system's task manager. "
    "After confirming it has stopped, remove the profile's .in-use directory and retry."
)
LOCAL_PROFILE_DIRECTORY_SWITCH = "profile-directory"
MSG_LOCAL_PROFILE_VIEWPORT = "Could not set the local browser viewport."
MSG_LOCAL_CLOSED_WHILE_OPENING = "the provider was closed while its browser was starting, so the browser was stopped"

LOCAL_BROWSER_PIPE_ARG = "--remote-debugging-pipe"
"""Makes Chromium read DevTools commands from fd 3 and answer on fd 4, and exit when fd 3 reaches end of file.

Nothing is ever sent on it: the pipe is held only so the kernel closes it when this process ends, however it ends,
and the browser follows. A ``SIGKILL`` runs no Python cleanup, but it still closes every descriptor.
"""

LOCAL_BROWSER_PIPE_SHELL = "/bin/sh"
LOCAL_BROWSER_PIPE_SCRIPT = 'exec "$0" "$@" 3<&0 4>/dev/null 0</dev/null'
"""Runs the browser with its stdin pipe as fd 3, and ``exec`` keeps the shell's PID for it.

The shell places the descriptors because Python cannot: naming 3 in ``pass_fds`` fails on macOS when an asyncio
event loop holds it, since its kqueue is not inherited across a fork, and a ``preexec_fn`` is unsafe with threads.
Nothing is sent on the pipe, so Chromium never answers and fd 4 can be ``/dev/null``.
"""

LOCAL_BROWSER_OWNER_FILE = "owner.json"
"""Who launched a local browser. A saved profile keeps it in its ``.in-use`` claim; a temporary profile in its root:
the PIDs of the process that launched the browser and of the browser, and the
PID namespace they are numbered in.

The browser's is null while it is being started with a CAPTCHA solver's extension in the root.

Read by the sweep before each launch, which removes a root once both have exited, or only the extension where the
browser is unknown and may still be running. A root from another namespace
(another container sharing the temp directory) is never removed: its PIDs mean nothing here.
"""

LOCAL_PID_NAMESPACE_LINK = "/proc/self/ns/pid"
"""Linux's name for this process's PID namespace. Elsewhere the namespace is recorded as empty.

A process that cannot read it on Linux records nothing and sweeps nothing: it cannot tell whose PIDs a record holds.
"""

LOCAL_BOOT_ID_FILE = "/proc/sys/kernel/random/boot_id"
"""Linux's id for this boot, recorded with the namespace: every kernel's first PID namespace has the same name.

A profile left in a temp directory that survives a reboot (``/var/tmp``, a custom ``TMPDIR``) then reads as another
machine's and is kept: the sweep would rather leave a folder behind than remove one still in use.
"""

MSG_LOCAL_NOT_SWEPT = (
    "Could not remove %s, a local browser profile a killed process left (%s). "
    "It holds that session's cookies and storage; the next local launch tries again."
)
MSG_LOCAL_EXTENSION_NOT_SWEPT = (
    "Could not remove %s, a CAPTCHA solver's extension a killed process left (%s). The next local launch tries again."
)
MSG_LOCAL_NOT_DISCARDED = (
    "Could not remove %s, the folder of a local browser session that did not start (%s). Remove it by hand."
)
MSG_LOCAL_NO_PID_NAMESPACE = "this system does not say which PID namespace it runs in"
MSG_LOCAL_OWNER_NOT_RECORDED = (
    "Could not record the owner of local browser profile %s (%s). "
    "If its process is killed, no later launch will remove it."
)

LOCAL_GUARD_POLL = 0.1
"""Seconds between tries for a lock that is waited on for a limited time."""
