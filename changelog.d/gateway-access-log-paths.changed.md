Gateway: the request lines `webrouter-gateway up` logs no longer include the query string. With `logging.level: DEBUG`, uvicorn's own debug lines are no longer printed; the Gateway's still are.
