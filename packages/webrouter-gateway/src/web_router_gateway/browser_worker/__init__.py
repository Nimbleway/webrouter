"""The browser worker: one Chromium session behind a private HTTPS API, in a container of its own.

The Gateway asks a worker for a browser instead of a vendor. A worker serves one session and then exits, so the next
one starts from a new process and empty storage. ``python -m web_router_gateway.browser_worker`` runs it.
"""
