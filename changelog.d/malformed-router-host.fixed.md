A remote router, HTTP decider or LiteLLM proxy URL with a malformed host, such as `https://a..b`, now raises `ConfigurationError` instead of a bare `UnicodeError`.
