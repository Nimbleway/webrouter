An `on_result` hook now hears an attempt still in flight when the call's `timeout=` ran out as failed with `DeadlineExceededError`. Before, it was reported with no error, as if it had answered.
