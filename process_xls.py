import argparse
import csv
import json
import os
import sys
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple


def _convert_cell_to_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def _normalize_header(name: str, index: int) -> str:
    # Remove diacritics/accents and spaces; keep other characters as-is
    normalized = unicodedata.normalize("NFKD", name)
    no_accents = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    base = no_accents.strip().upper().replace(" ", "")
    if not base:
        base = f"COL_{index + 1}"
    return base


def _dedupe_headers(headers: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    result: List[str] = []
    for h in headers:
        if h in seen:
            seen[h] += 1
            result.append(f"{h}_{seen[h]}")
        else:
            seen[h] = 1
            result.append(h)
    return result


def _rows_to_kv_format(
    rows: List[Dict[str, str]],
    headers: List[str],
    max_cols: int,
) -> List[Dict[str, Dict[str, str]]]:
    kv_rows: List[Dict[str, Dict[str, str]]] = []
    num_cols = min(max_cols, len(headers))
    for row in rows:
        obj: Dict[str, Dict[str, str]] = {}
        for col_idx in range(num_cols):
            col_key = f"COL_{col_idx + 1:02d}"
            header_name = headers[col_idx]
            value = row.get(header_name, "")
            obj[col_key] = {
                "nombre_campo": header_name,
                "valor_campo": value,
            }
        kv_rows.append(obj)
    return kv_rows


def extract_first_n_columns_as_text(
    filepath: str,
    max_cols: int = 20,
    sheet: Optional[str] = None,
    keep_empty_rows: bool = False,
    limit_rows: Optional[int] = None,
    csv_delimiter: Optional[str] = None,
    csv_encoding: str = "utf-8-sig",
    normalize: bool = True,
    output_format: str = "kv",
) -> Tuple[List[Dict[str, str]], Dict[str, Any]]:
    _, ext = os.path.splitext(filepath)
    ext = ext.lower()

    if ext == ".xlsx":
        # Use openpyxl
        from openpyxl import load_workbook  # type: ignore

        wb = load_workbook(filename=filepath, data_only=True, read_only=True)
        if sheet is None:
            ws = wb.worksheets[0]
            sheet_name = ws.title
        else:
            if isinstance(sheet, str):
                try:
                    ws = wb[sheet]
                except KeyError as exc:
                    available = [ws_.title for ws_ in wb.worksheets]
                    raise ValueError(json.dumps({
                        "status": "error",
                        "error_code": "SHEET_NOT_FOUND",
                        "message": "La hoja solicitada no existe.",
                        "details": {"requested": sheet, "available": available},
                    }, ensure_ascii=False)) from exc
                sheet_name = sheet
            else:
                ws = wb.worksheets[int(sheet)]
                sheet_name = ws.title

        header_cells = next(ws.iter_rows(values_only=True))
        raw_headers: List[str] = []
        for col_idx in range(max_cols):
            raw = header_cells[col_idx] if header_cells is not None and len(header_cells) > col_idx else None
            text_header = _convert_cell_to_text(raw)
            if normalize:
                raw_headers.append(_normalize_header(text_header, col_idx))
            else:
                base = text_header if text_header.strip() != "" else f"COL_{col_idx + 1}"
                raw_headers.append(base)
        headers = _dedupe_headers(raw_headers)

        rows: List[Dict[str, str]] = []
        total_rows = 0
        for row in ws.iter_rows(values_only=True, min_row=2):
            total_rows += 1
            row_dict: Dict[str, str] = {}
            empty = True
            for col_idx in range(max_cols):
                value = row[col_idx] if row is not None and len(row) > col_idx else None
                text = _convert_cell_to_text(value)
                if text != "":
                    empty = False
                row_dict[headers[col_idx]] = text
            if not empty or keep_empty_rows:
                rows.append(row_dict)
            if limit_rows is not None and len(rows) >= limit_rows:
                break
        meta = {
            "file_type": "xlsx",
            "sheet": sheet_name,
            "max_cols": max_cols,
            "columns_used": headers,
            "rows_total": total_rows,
            "rows_returned": len(rows),
            "skipped_rows": total_rows - len(rows),
        }
        if output_format.lower() == "kv":
            return _rows_to_kv_format(rows, headers, max_cols), meta
        return rows, meta

    if ext == ".xls":
        # Use xlrd for legacy .xls
        import xlrd  # type: ignore

        book = xlrd.open_workbook(filepath)
        if sheet is None:
            sheet_obj = book.sheet_by_index(0)
            sheet_name = sheet_obj.name
        else:
            if isinstance(sheet, str):
                try:
                    sheet_obj = book.sheet_by_name(sheet)
                except Exception as exc:
                    available = [s.name for s in book.sheets()]
                    raise ValueError(json.dumps({
                        "status": "error",
                        "error_code": "SHEET_NOT_FOUND",
                        "message": "La hoja solicitada no existe.",
                        "details": {"requested": sheet, "available": available},
                    }, ensure_ascii=False)) from exc
                sheet_name = sheet
            else:
                sheet_obj = book.sheet_by_index(int(sheet))
                sheet_name = sheet_obj.name

        # Build headers from first row
        raw_headers: List[str] = []
        for col_idx in range(max_cols):
            if sheet_obj.ncols > col_idx:
                cell_value = sheet_obj.cell_value(0, col_idx)
            else:
                cell_value = None
            text_header = _convert_cell_to_text(cell_value)
            if normalize:
                raw_headers.append(_normalize_header(text_header, col_idx))
            else:
                base = text_header if text_header.strip() != "" else f"COL_{col_idx + 1}"
                raw_headers.append(base)
        headers = _dedupe_headers(raw_headers)

        rows: List[Dict[str, str]] = []
        total_rows = 0
        for r in range(1, sheet_obj.nrows):
            total_rows += 1
            row_dict: Dict[str, str] = {}
            empty = True
            for col_idx in range(max_cols):
                if sheet_obj.ncols > col_idx:
                    value = sheet_obj.cell_value(r, col_idx)
                else:
                    value = None
                text = _convert_cell_to_text(value)
                if text != "":
                    empty = False
                row_dict[headers[col_idx]] = text
            if not empty or keep_empty_rows:
                rows.append(row_dict)
            if limit_rows is not None and len(rows) >= limit_rows:
                break
        meta = {
            "file_type": "xls",
            "sheet": sheet_name,
            "max_cols": max_cols,
            "columns_used": headers,
            "rows_total": total_rows,
            "rows_returned": len(rows),
            "skipped_rows": total_rows - len(rows),
        }
        if output_format.lower() == "kv":
            return _rows_to_kv_format(rows, headers, max_cols), meta
        return rows, meta

    if ext == ".csv":
        # CSV handling
        delimiter = csv_delimiter
        # Sniff delimiter if not provided
        if delimiter is None:
            try:
                with open(filepath, "r", encoding=csv_encoding, newline="") as f:
                    sample = f.read(4096)
                    f.seek(0)
                    dialect = csv.Sniffer().sniff(sample)
                    delimiter = dialect.delimiter
            except Exception:
                delimiter = ","

        with open(filepath, "r", encoding=csv_encoding, newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            try:
                first_row = next(reader)
            except StopIteration:
                return [], {"file_type": "csv", "max_cols": max_cols, "columns_used": [], "rows_total": 0, "rows_returned": 0, "skipped_rows": 0}

            raw_headers = []
            for col_idx in range(max_cols):
                cell = first_row[col_idx] if len(first_row) > col_idx else ""
                text_header = _convert_cell_to_text(cell)
                if normalize:
                    raw_headers.append(_normalize_header(text_header, col_idx))
                else:
                    base = text_header if text_header.strip() != "" else f"COL_{col_idx + 1}"
                    raw_headers.append(base)
            headers = _dedupe_headers(raw_headers)

            rows: List[Dict[str, str]] = []
            total_rows = 0
            for row in reader:
                total_rows += 1
                row_dict: Dict[str, str] = {}
                empty = True
                for col_idx in range(max_cols):
                    cell = row[col_idx] if len(row) > col_idx else ""
                    text = _convert_cell_to_text(cell)
                    if text != "":
                        empty = False
                    row_dict[headers[col_idx]] = text
                if not empty or keep_empty_rows:
                    rows.append(row_dict)
                if limit_rows is not None and len(rows) >= limit_rows:
                    break

        meta = {
            "file_type": "csv",
            "delimiter": delimiter,
            "encoding": csv_encoding,
            "max_cols": max_cols,
            "columns_used": headers,
            "rows_total": total_rows,
            "rows_returned": len(rows),
            "skipped_rows": total_rows - len(rows),
        }
        if output_format.lower() == "kv":
            return _rows_to_kv_format(rows, headers, max_cols), meta
        return rows, meta

    raise ValueError("Unsupported file extension. Use .xlsx, .xls or .csv")


def _guess_extension_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    path = parsed.path
    _, ext = os.path.splitext(path)
    ext = ext.lower()
    if ext in {".xlsx", ".xls", ".csv"}:
        return ext
    return ".xlsx"


def _download_to_temp(url: str, suggested_ext: Optional[str] = None) -> Tuple[str, int]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        data = resp.read()
    ext = suggested_ext or _guess_extension_from_url(url)
    fd, tmp_path = tempfile.mkstemp(suffix=ext, prefix="dl_")
    os.close(fd)
    with open(tmp_path, "wb") as f:
        f.write(data)
    return tmp_path, len(data)


def main() -> None:
    parser = argparse.ArgumentParser(description="Procesa XLSX/XLS/CSV y devuelve JSON con primeras N columnas como texto")
    parser.add_argument("source", nargs="?", default=None, help="Ruta local o URL (http/https)")
    parser.add_argument("--max-cols", type=int, default=20)
    parser.add_argument("--sheet", type=str, default=None, help="Nombre o índice de hoja (solo Excel)")
    parser.add_argument("--keep-empty-rows", action="store_true")
    parser.add_argument("--limit-rows", type=int, default=None)
    parser.add_argument("--csv-delimiter", type=str, default=None)
    parser.add_argument("--csv-encoding", type=str, default="utf-8-sig")
    parser.add_argument("--meta", action="store_true", help="Incluir metadatos en la respuesta")
    parser.add_argument("--id", dest="request_id", type=str, default=None, help="Identificador de la solicitud")
    args = parser.parse_args()

    if args.source is None:
        print(json.dumps({
            "status": "error",
            "error_code": "MISSING_SOURCE",
            "message": "Debe proporcionar una ruta local o URL.",
            "details": {},
        }, ensure_ascii=False))
        sys.exit(1)

    source = args.source
    is_url = source.lower().startswith("http://") or source.lower().startswith("https://")
    downloaded_path = None
    downloaded_bytes = 0
    if is_url:
        # Download to temp
        suggested_ext = _guess_extension_from_url(source)
        downloaded_path, downloaded_bytes = _download_to_temp(source, suggested_ext)
        filepath = downloaded_path
    else:
        filepath = source
        if not os.path.exists(filepath):
            print(json.dumps({
                "status": "error",
                "error_code": "FILE_NOT_FOUND",
                "message": "No se encontró el archivo.",
                "details": {"path": filepath},
            }, ensure_ascii=False))
            sys.exit(1)

    try:
        data, meta = extract_first_n_columns_as_text(
            filepath=filepath,
            max_cols=args.max_cols,
            sheet=args.sheet,
            keep_empty_rows=args.keep_empty_rows,
            limit_rows=args.limit_rows,
            csv_delimiter=args.csv_delimiter,
            csv_encoding=args.csv_encoding,
        )
        # enrich meta
        if is_url:
            meta["source_url"] = source
            meta["downloaded_bytes"] = downloaded_bytes
        if args.request_id:
            meta["request_id"] = args.request_id
        if args.meta:
            print(json.dumps({
                "status": "ok",
                "message": f"Leído {meta.get('rows_total', 0)} filas ({meta.get('rows_returned', 0)} devueltas), {meta.get('max_cols', 0)} columnas",
                "meta": meta,
                "data": data,
            }, ensure_ascii=False))
        else:
            print(json.dumps(data, ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001
        # If we propagated a JSON error message inside ValueError, print it raw
        try:
            payload = json.loads(str(exc))
            print(json.dumps(payload, ensure_ascii=False))
        except Exception:
            print(json.dumps({
                "status": "error",
                "error_code": "UNEXPECTED_ERROR",
                "message": str(exc),
                "details": {"path": filepath, "source": source},
            }, ensure_ascii=False))
        sys.exit(2)
    finally:
        if downloaded_path and os.path.exists(downloaded_path):
            try:
                os.remove(downloaded_path)
            except Exception:
                pass


if __name__ == "__main__":
    main()


