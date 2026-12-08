import json
import logging
import sys

from jobkb.core.logging import ConsoleFormatter, JsonFormatter, request_id_var


def _record(message: str = "hello %s", args: tuple[object, ...] = ("world",)) -> logging.LogRecord:
    return logging.LogRecord("jobkb.test", logging.INFO, __file__, 1, message, args, None)


def test_json_formatter_emits_one_parseable_object() -> None:
    payload = json.loads(JsonFormatter().format(_record()))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "jobkb.test"
    assert payload["message"] == "hello world"
    assert payload["timestamp"].endswith("+00:00")
    assert "request_id" not in payload


def test_json_formatter_includes_request_id_and_extra_fields() -> None:
    record = _record()
    record.user_id = "u-1"
    token = request_id_var.set("req-123")
    try:
        payload = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(token)

    assert payload["request_id"] == "req-123"
    assert payload["user_id"] == "u-1"


def test_json_formatter_includes_exception_traceback() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        record = logging.LogRecord(
            "jobkb.test", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )

    payload = json.loads(JsonFormatter().format(record))

    assert "ValueError: boom" in payload["exception"]


def test_console_formatter_is_single_line_with_extras() -> None:
    record = _record()
    record.check = "database"

    line = ConsoleFormatter().format(record)

    assert "\n" not in line
    assert "INFO" in line
    assert "jobkb.test: hello world" in line
    assert "check=database" in line
