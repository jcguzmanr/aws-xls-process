import json
import os
import tempfile
from typing import Any, Dict, Optional, Tuple

from process_xls import (
    _download_to_temp,
    extract_first_n_columns_as_text,
)

try:
    import boto3  # type: ignore
except Exception:  # pragma: no cover - boto3 is available in Lambda runtime
    boto3 = None  # type: ignore


def _parse_event_param(event: Dict[str, Any], name: str) -> Optional[str]:
    # 1) HTTP API/Function URL querystring
    qs = event.get("queryStringParameters") or {}
    if isinstance(qs, dict) and name in qs and qs[name] is not None:
        return str(qs[name])

    # 2) REST API (multiValueQueryStringParameters)
    mqs = event.get("multiValueQueryStringParameters") or {}
    if isinstance(mqs, dict) and name in mqs and mqs[name]:
        return str(mqs[name][0])

    # 3) JSON body
    body = event.get("body")
    if body:
        try:
            payload = json.loads(body) if isinstance(body, str) else body
            if isinstance(payload, dict) and name in payload:
                return None if payload[name] is None else str(payload[name])
        except Exception:
            pass

    # 4) Direct event
    if name in event and event[name] is not None:
        return str(event[name])

    return None


def _is_s3_uri(path: str) -> bool:
    return path.startswith("s3://")


def _download_s3_to_temp(s3_uri: str) -> Tuple[str, int]:
    if boto3 is None:
        raise RuntimeError("boto3 no está disponible en el entorno de ejecución")

    # Parse s3://bucket/key
    _, remainder = s3_uri.split("s3://", 1)
    bucket, key = remainder.split("/", 1)

    s3 = boto3.client("s3")
    fd, tmp_path = tempfile.mkstemp(prefix="s3_")
    os.close(fd)
    s3.download_file(Bucket=bucket, Key=key, Filename=tmp_path)
    size = os.path.getsize(tmp_path)
    return tmp_path, size


def _bool_from_str(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "t", "yes", "y"}


def _int_from_str(value: Optional[str], default: Optional[int]) -> Optional[int]:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except Exception:
        return default


def _response(status_code: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json; charset=utf-8",
            "Access-Control-Allow-Origin": "*",
        },
        "body": json.dumps(payload, ensure_ascii=False),
    }


def handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:  # noqa: ANN401 - AWS signature
    # Expected param: `source`. Always reads the first sheet when applicable.
    # `source` can be: http(s) URL, local tmp path (for tests), or s3://bucket/key
    source = _parse_event_param(event, "source")
    # Force first sheet behavior by not accepting external `sheet` override
    sheet = None

    if not source:
        return _response(400, {
            "status": "error",
            "error_code": "MISSING_SOURCE",
            "message": "Debe proporcionar el parámetro 'source'.",
            "details": {"expected": ["source"]},
        })

    # Optional parameters (typed)
    max_cols = _int_from_str(_parse_event_param(event, "max_cols"), 20)
    limit_rows = _int_from_str(_parse_event_param(event, "limit_rows"), None)
    keep_empty_rows = _bool_from_str(_parse_event_param(event, "keep_empty_rows"), False)
    csv_delimiter = _parse_event_param(event, "csv_delimiter")
    csv_encoding = _parse_event_param(event, "csv_encoding") or "utf-8-sig"
    include_meta = _bool_from_str(_parse_event_param(event, "meta"), True)
    request_id = _parse_event_param(event, "id")
    # Default normalize to False to preserve original header names unless specified
    normalize = _bool_from_str(_parse_event_param(event, "normalize"), False)
    output_format = (_parse_event_param(event, "format") or "kv").lower()

    tmp_path: Optional[str] = None
    downloaded_bytes = 0
    try:
        is_url = source.lower().startswith("http://") or source.lower().startswith("https://")
        if is_url:
            tmp_path, downloaded_bytes = _download_to_temp(source)
            filepath = tmp_path
        elif _is_s3_uri(source):
            tmp_path, downloaded_bytes = _download_s3_to_temp(source)
            filepath = tmp_path
        else:
            filepath = source

        data, meta = extract_first_n_columns_as_text(
            filepath=filepath,
            max_cols=max_cols if max_cols is not None else 20,
            sheet=sheet,
            keep_empty_rows=keep_empty_rows,
            limit_rows=limit_rows,
            csv_delimiter=csv_delimiter,
            csv_encoding=csv_encoding,
            normalize=normalize,
            output_format=output_format,
        )

        if is_url or _is_s3_uri(source):
            meta["downloaded_bytes"] = downloaded_bytes
            meta["source"] = source
        if request_id:
            meta["request_id"] = request_id

        if include_meta:
            return _response(200, {
                "status": "ok",
                "message": f"Leído {meta.get('rows_total', 0)} filas ({meta.get('rows_returned', 0)} devueltas), {meta.get('max_cols', 0)} columnas",
                "meta": meta,
                "data": data,
            })
        return _response(200, {
            "status": "ok",
            "data": data,
        })

    except Exception as exc:  # noqa: BLE001
        try:
            payload = json.loads(str(exc))
            return _response(400, payload)
        except Exception:
            return _response(500, {
                "status": "error",
                "error_code": "UNEXPECTED_ERROR",
                "message": str(exc),
                "details": {"source": source},
            })
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


