A `max` extract with a `hedge` no longer reports a charge to `on_result` for a backend the hedge was still holding back when the call's `timeout=` ran out. Nothing was sent to it.
