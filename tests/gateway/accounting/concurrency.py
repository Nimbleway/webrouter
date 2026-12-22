"""Start many workers at the same instant, each on its own connection."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, TypeVar

from tests.gateway.accounting.db import Db

T = TypeVar("T")


def contend(connect: Callable[[], Db], workers: int, work: Callable[[Db, int], T]) -> list[T]:
    """Open one connection per worker, release them together, and return each worker's result in order.

    A worker that raises fails the call with that exception, after all have finished.
    """
    connections = [connect() for _ in range(workers)]
    gate = threading.Barrier(workers)
    results: list[Any] = [None] * workers
    errors: list[BaseException] = []

    def run(index: int) -> None:
        try:
            gate.wait()
            results[index] = work(connections[index], index)
        except BaseException as error:
            errors.append(error)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    return results
