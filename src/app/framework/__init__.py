"""Technical building blocks the application relies on, with no business logic.

    config.py       settings (env vars > .env > config/<APP_ENV>.env > defaults)
    logging.py      log format
    exceptions.py   AppError and its subclasses (mapped to HTTP codes in main.py)
    gateways/       implementation of the external components: aws/, databricks/...
"""
