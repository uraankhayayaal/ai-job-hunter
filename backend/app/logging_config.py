"""JSON-логирование: единый JsonFormatter для root и uvicorn-логгеров.

Uvicorn запускается с log_config=None (см. run.py), чтобы не переопределял
нашу конфигурацию. Запись access-лога uvicorn несёт в record.args кортеж из 5
значений — JsonFormatter использует record.getMessage(), который корректно
форматирует и обычные записи, и access-записи.
"""
import json
import logging
import sys
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())

    # uvicorn-логгеры прокидывают записи в root (propagate=True), но глушим
    # дублирование, если uvicorn всё же добавил собственные хендлеры.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
