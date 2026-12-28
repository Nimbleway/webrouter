Routers now refuse `accuracy=` that holds no scores at any goal. Before, a `DeciderRouter` accepted `accuracy={}` without a quality goal, and `{"search": {}}` at every goal.
