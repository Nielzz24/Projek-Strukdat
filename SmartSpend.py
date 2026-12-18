"""SmartSpend AI - personal expense tracking and analysis."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterator

import pymysql
from pymysql.cursors import DictCursor
import requests
import streamlit as st

import halaman_1_autentikasi as auth_page
import halaman_2_ringkasan as dashboard_page
import halaman_3_pengeluaran as expenses_page
import halaman_4_pemasukan as income_page
import halaman_5_ai_laporan as ai_reports_page
from merge_sort import merge_sort
from halaman_2_ringkasan import category_totals
from halaman_3_pengeluaran import (
    filter_transactions,
    normalize_import_rows,
    parse_amount,
    read_uploaded_file,
    sort_transactions,
    undo_last_transaction,
)
from halaman_5_ai_laporan import (
    _make_excel_report,
    _make_pdf_report,
    answer_local_question,
    ask_gemini,
    local_financial_analysis,
    transaction_summary,
)

APP_TITLE = "SmartSpend AI"


CURRENCIES = [
    "IDR",
    "USD",
    "EUR",
    "SGD",
    "MYR",
    "JPY",
    "GBP",
    "AUD",
    "CNY",
    "KRW",
    "THB",
    "SAR",
    "CAD",
    "CHF",
    "NZD",
    "HKD",
]


CATEGORIES = [
    "Makanan",
    "Transportasi",
    "Belanja",
    "Hiburan",
    "Tagihan",
    "Pendidikan",
    "Kesehatan",
    "Tempat Tinggal",
    "Lainnya",
]

EXCHANGE_RATE_URL = "https://open.er-api.com/v6/latest/{currency}"

DB_ENGINE = os.getenv("SMARTSPEND_DB_ENGINE", "sqlite").strip().lower()


DATABASE_PATH = Path(
    os.getenv(
        "SMARTSPEND_DB_PATH",
        str(Path(__file__).resolve().with_name("smartspend.db")),
    )
)


MYSQL_HOST = os.getenv("SMARTSPEND_MYSQL_HOST", "localhost")


MYSQL_PORT = int(os.getenv("SMARTSPEND_MYSQL_PORT", "3306"))


MYSQL_DATABASE = os.getenv("SMARTSPEND_MYSQL_DATABASE", "smartspend")


MYSQL_USER = os.getenv("SMARTSPEND_MYSQL_USER", "smartspend_app")


MYSQL_PASSWORD = os.getenv("SMARTSPEND_MYSQL_PASSWORD", "")


LEGACY_SQLITE_PATH = Path(
    os.getenv("SMARTSPEND_LEGACY_SQLITE_PATH", str(DATABASE_PATH))
)


PASSWORD_ITERATIONS = 310_000


PASSWORD_SALT_BYTES = 16

DATABASE_ERRORS = (sqlite3.Error, pymysql.MySQLError)
APPLICATION_DATABASE_ERRORS = (*DATABASE_ERRORS, RuntimeError)


class DatabaseConnection:
    """Provide one execute API for the SQLite and MySQL backends."""

    def __init__(self, connection: Any, dialect: str) -> None:
        self._connection = connection
        self.dialect = dialect

    def execute(self, query: str, parameters: tuple[Any, ...] = ()) -> Any:
        if self.dialect == "sqlite":
            return self._connection.execute(query, parameters)
        cursor = self._connection.cursor()
        cursor.execute(query.replace("?", "%s"), parameters)
        return cursor

    def executemany(
        self, query: str, parameters: list[tuple[Any, ...]]
    ) -> Any:
        if self.dialect == "sqlite":
            return self._connection.executemany(query, parameters)
        cursor = self._connection.cursor()
        cursor.executemany(query.replace("?", "%s"), parameters)
        return cursor

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()


@contextmanager
def _connect_database() -> Iterator[DatabaseConnection]:
    """Open a transaction-scoped database connection and always close it."""
    if DB_ENGINE == "sqlite":
        raw_connection = sqlite3.connect(DATABASE_PATH, timeout=10)
        raw_connection.row_factory = sqlite3.Row
        raw_connection.execute("PRAGMA foreign_keys = ON")
        connection = DatabaseConnection(raw_connection, "sqlite")
    elif DB_ENGINE == "mysql":
        if not MYSQL_PASSWORD:
            raise RuntimeError(
                "SMARTSPEND_MYSQL_PASSWORD belum diatur. Atur kredensial MySQL "
                "di environment atau gunakan backend SQLite lokal."
            )
        raw_connection = pymysql.connect(
            host=MYSQL_HOST,
            port=MYSQL_PORT,
            user=MYSQL_USER,
            password=MYSQL_PASSWORD,
            database=MYSQL_DATABASE,
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
            connect_timeout=10,
        )
        connection = DatabaseConnection(raw_connection, "mysql")
    else:
        raise RuntimeError(
            "SMARTSPEND_DB_ENGINE harus bernilai 'mysql' atau 'sqlite'."
        )
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database() -> None:
    """Create application tables in the configured database."""
    if DB_ENGINE == "sqlite":
        DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _connect_database() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS financial_records (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL CHECK (kind IN ('expense', 'income')),
                    date TEXT NOT NULL,
                    original_amount REAL NOT NULL CHECK (original_amount > 0),
                    currency TEXT NOT NULL,
                    exchange_rate REAL NOT NULL CHECK (exchange_rate > 0),
                    amount_idr REAL NOT NULL CHECK (amount_idr > 0),
                    category TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_records_user_kind_date "
                "ON financial_records(user_id, kind, date)"
            )
        return
    if DB_ENGINE != "mysql":
        raise RuntimeError(
            "SMARTSPEND_DB_ENGINE harus bernilai 'mysql' atau 'sqlite'."
        )

    with _connect_database() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(30) NOT NULL,
                password_salt BINARY(16) NOT NULL,
                password_hash BINARY(32) NOT NULL,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE KEY uq_users_username (username)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS financial_records (
                sequence_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                id CHAR(36) NOT NULL UNIQUE,
                user_id BIGINT UNSIGNED NOT NULL,
                kind ENUM('expense', 'income') NOT NULL,
                date DATE NOT NULL,
                original_amount DECIMAL(20, 4) NOT NULL,
                currency CHAR(3) NOT NULL,
                exchange_rate DECIMAL(24, 8) NOT NULL,
                amount_idr DECIMAL(24, 4) NOT NULL,
                category VARCHAR(100) NOT NULL,
                description VARCHAR(500) NOT NULL DEFAULT '',
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                KEY idx_records_user_kind_date (user_id, kind, date),
                CONSTRAINT fk_records_user FOREIGN KEY (user_id)
                    REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS migration_state (
                source_hash CHAR(64) NOT NULL PRIMARY KEY,
                source_path TEXT NOT NULL,
                migrated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """
        )
    migrate_legacy_sqlite(LEGACY_SQLITE_PATH)


def migrate_legacy_sqlite(source_path: Path) -> int:
    """Copy the existing SQLite accounts and records to MySQL exactly once."""
    source_path = Path(source_path)
    if not source_path.is_file():
        return 0
    source_path_key = str(source_path.resolve())
    source_hash = hashlib.sha256(source_path_key.encode("utf-8")).hexdigest()

    with _connect_database() as connection:
        already_migrated = connection.execute(
            "SELECT source_hash FROM migration_state WHERE source_hash = ?",
            (source_hash,),
        ).fetchone()
    if already_migrated:
        return 0

    source: sqlite3.Connection | None = None
    try:
        source_uri = source_path.resolve().as_uri() + "?mode=ro"
        source = sqlite3.connect(source_uri, uri=True)
        source.row_factory = sqlite3.Row
        tables = {
            row["name"]
            for row in source.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if not {"users", "financial_records"}.issubset(tables):
            return 0
        users = source.execute(
            "SELECT id, username, password_salt, password_hash "
            "FROM users ORDER BY id"
        ).fetchall()
        record_columns = {
            row["name"] for row in source.execute("PRAGMA table_info(financial_records)")
        }
        required_columns = {
            "id",
            "user_id",
            "date",
            "original_amount",
            "currency",
            "exchange_rate",
            "amount_idr",
            "category",
            "description",
        }
        if not required_columns.issubset(record_columns):
            raise RuntimeError(
                "Struktur tabel financial_records pada SQLite tidak dikenali; "
                "database lama tidak diubah."
            )
        kind_expression = "kind" if "kind" in record_columns else "'expense' AS kind"
        records = source.execute(
            f"""
            SELECT id, user_id, {kind_expression}, date, original_amount, currency,
                   exchange_rate, amount_idr, category, description
            FROM financial_records
            ORDER BY rowid
            """
        ).fetchall()
    except sqlite3.Error as exc:
        raise RuntimeError(f"Gagal membaca database SQLite lama: {exc}") from exc
    finally:
        if source is not None:
            source.close()

    try:
        with _connect_database() as connection:
            already_migrated = connection.execute(
                "SELECT source_hash FROM migration_state WHERE source_hash = ?",
                (source_hash,),
            ).fetchone()
            if already_migrated:
                return 0
            connection.executemany(
                """
                INSERT INTO users(id, username, password_salt, password_hash)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        int(user["id"]),
                        str(user["username"]),
                        bytes(user["password_salt"]),
                        bytes(user["password_hash"]),
                    )
                    for user in users
                ],
            )
            connection.executemany(
                """
                INSERT INTO financial_records(
                    id, user_id, kind, date, original_amount, currency,
                    exchange_rate, amount_idr, category, description
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        str(record["id"]),
                        int(record["user_id"]),
                        str(record["kind"]),
                        str(record["date"]),
                        float(record["original_amount"]),
                        str(record["currency"]),
                        float(record["exchange_rate"]),
                        float(record["amount_idr"]),
                        str(record["category"]),
                        str(record["description"] or ""),
                    )
                    for record in records
                ],
            )
            connection.execute(
                "INSERT INTO migration_state(source_hash, source_path) VALUES (?, ?)",
                (source_hash, source_path_key),
            )
    except pymysql.IntegrityError as exc:
        raise RuntimeError(
            "Migrasi SQLite dibatalkan karena akun atau catatan dengan ID yang "
            "sama sudah ada di MySQL. Data sumber tetap aman; periksa database "
            "MySQL tujuan sebelum mencoba kembali."
        ) from exc
    return len(users) + len(records)


# --- Fitur data pengguna: memuat, menyimpan, dan menghapus catatan keuangan ---
def load_user_records(user_id: int, kind: str) -> list[dict[str, Any]]:
    """Load one user's financial records of the requested kind."""
    if kind not in {"expense", "income"}:
        raise ValueError(f"Jenis catatan tidak dikenal: {kind}")
    order_column = "rowid" if DB_ENGINE == "sqlite" else "sequence_id"
    with _connect_database() as connection:
        rows = connection.execute(
            f"""
            SELECT id, date, original_amount, currency, exchange_rate, amount_idr,
                   category, description
            FROM financial_records
            WHERE user_id = ? AND kind = ?
            ORDER BY {order_column}
            """,
            (user_id, kind),
        ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "date": str(row["date"]),
            "original_amount": float(row["original_amount"]),
            "currency": str(row["currency"]),
            "exchange_rate": float(row["exchange_rate"]),
            "amount_idr": float(row["amount_idr"]),
            "category": str(row["category"]),
            "description": str(row["description"]),
        }
        for row in rows
    ]


def save_user_records(
    user_id: int, records: list[dict[str, Any]], kind: str
) -> None:
    """Persist records atomically and associate them with the authenticated user."""
    if kind not in {"expense", "income"}:
        raise ValueError(f"Jenis catatan tidak dikenal: {kind}")
    values = [
        (
            str(record["id"]),
            user_id,
            kind,
            str(record["date"]),
            float(record["original_amount"]),
            str(record["currency"]),
            float(record["exchange_rate"]),
            float(record["amount_idr"]),
            str(record["category"]),
            str(record.get("description", "")),
        )
        for record in records
    ]
    with _connect_database() as connection:
        connection.executemany(
            """
            INSERT INTO financial_records(
                id, user_id, kind, date, original_amount, currency,
                exchange_rate, amount_idr, category, description
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )


def delete_user_record(user_id: int, record_id: str, kind: str) -> bool:
    """Delete a record only when it belongs to the authenticated user."""
    if kind not in {"expense", "income"}:
        raise ValueError(f"Jenis catatan tidak dikenal: {kind}")
    with _connect_database() as connection:
        cursor = connection.execute(
            "DELETE FROM financial_records WHERE id = ? AND user_id = ? AND kind = ?",
            (record_id, user_id, kind),
        )
        return cursor.rowcount == 1


class GoogleSheetsSyncError(RuntimeError):
    """Raised when a configured Google Sheets sync cannot be completed."""


def _google_sheets_settings() -> tuple[str, str, str] | None:
    spreadsheet_id = os.getenv("SMARTSPEND_GOOGLE_SHEETS_ID", "").strip()
    credentials_file = os.getenv(
        "SMARTSPEND_GOOGLE_SERVICE_ACCOUNT_FILE", ""
    ).strip()
    credentials_json = os.getenv(
        "SMARTSPEND_GOOGLE_SERVICE_ACCOUNT_JSON", ""
    ).strip()
    if not spreadsheet_id or not (credentials_file or credentials_json):
        return None
    return spreadsheet_id, credentials_file, credentials_json


def _load_all_records_for_google_sheets() -> list[dict[str, Any]]:
    """Load financial records from every account, without account credentials."""
    order_column = "rowid" if DB_ENGINE == "sqlite" else "sequence_id"
    with _connect_database() as connection:
        rows = connection.execute(
            f"""
            SELECT users.username, financial_records.id, financial_records.kind,
                   financial_records.date, financial_records.original_amount,
                   financial_records.currency, financial_records.exchange_rate,
                   financial_records.amount_idr, financial_records.category,
                   financial_records.description
            FROM financial_records
            JOIN users ON users.id = financial_records.user_id
            ORDER BY financial_records.{order_column}
            """
        ).fetchall()
    return [
        {
            "username": str(row["username"]),
            "id": str(row["id"]),
            "kind": str(row["kind"]),
            "date": str(row["date"]),
            "original_amount": float(row["original_amount"]),
            "currency": str(row["currency"]),
            "exchange_rate": float(row["exchange_rate"]),
            "amount_idr": float(row["amount_idr"]),
            "category": str(row["category"]),
            "description": str(row["description"]),
        }
        for row in rows
    ]


def _google_sheets_tables(
    records: list[dict[str, Any]],
) -> tuple[list[list[Any]], list[list[Any]]]:
    transaction_rows: list[list[Any]] = [
        [
            "username",
            "record_id",
            "jenis",
            "tanggal",
            "nominal_asli",
            "mata_uang",
            "kurs",
            "nominal_idr",
            "kategori",
            "deskripsi",
        ]
    ]
    category_totals: dict[str, float] = {}
    monthly_totals: dict[str, dict[str, float]] = {}
    for record in records:
        kind = str(record["kind"])
        amount_idr = float(record["amount_idr"])
        record_date = str(record["date"])
        transaction_rows.append(
            [
                str(record["username"]),
                str(record["id"]),
                "Pengeluaran" if kind == "expense" else "Pemasukan",
                record_date,
                float(record["original_amount"]),
                str(record["currency"]),
                float(record["exchange_rate"]),
                amount_idr,
                str(record["category"]),
                str(record["description"]),
            ]
        )
        month = record_date[:7]
        monthly_totals.setdefault(month, {"income": 0.0, "expense": 0.0})[
            kind
        ] += amount_idr
        if kind == "expense":
            category = str(record["category"])
            category_totals[category] = (
                category_totals.get(category, 0.0) + amount_idr
            )

    categories = merge_sort(category_totals.items())
    months = merge_sort(monthly_totals.items())
    dashboard_rows: list[list[Any]] = [
        [
            "Kategori Pengeluaran",
            "Total (IDR)",
            "",
            "Bulan",
            "Pemasukan (IDR)",
            "Pengeluaran (IDR)",
        ]
    ]
    for index in range(max(len(categories), len(months))):
        category, category_total = (
            categories[index] if index < len(categories) else ("", "")
        )
        month, totals = months[index] if index < len(months) else ("", {})
        dashboard_rows.append(
            [
                category,
                category_total,
                "",
                month,
                totals.get("income", ""),
                totals.get("expense", ""),
            ]
        )
    return transaction_rows, dashboard_rows


def _google_sheets_chart_requests(
    dashboard_sheet_id: int,
    category_count: int,
    month_count: int,
    existing_chart_ids: list[int],
) -> list[dict[str, Any]]:
    requests: list[dict[str, Any]] = [
        {"deleteEmbeddedObject": {"objectId": chart_id}}
        for chart_id in existing_chart_ids
    ]
    if category_count:
        requests.append(
            {
                "addChart": {
                    "chart": {
                        "spec": {
                            "title": "Pengeluaran per Kategori",
                            "basicChart": {
                                "chartType": "BAR",
                                "legendPosition": "NO_LEGEND",
                                "domains": [
                                    {
                                        "domain": {
                                            "sourceRange": {
                                                "sources": [
                                                    {
                                                        "sheetId": dashboard_sheet_id,
                                                        "startRowIndex": 1,
                                                        "endRowIndex": category_count + 1,
                                                        "startColumnIndex": 0,
                                                        "endColumnIndex": 1,
                                                    }
                                                ]
                                            }
                                        }
                                    }
                                ],
                                "series": [
                                    {
                                        "series": {
                                            "sourceRange": {
                                                "sources": [
                                                    {
                                                        "sheetId": dashboard_sheet_id,
                                                        "startRowIndex": 1,
                                                        "endRowIndex": category_count + 1,
                                                        "startColumnIndex": 1,
                                                        "endColumnIndex": 2,
                                                    }
                                                ]
                                            }
                                        },
                                        "targetAxis": "BOTTOM_AXIS",
                                    }
                                ],
                            },
                        },
                        "position": {
                            "overlayPosition": {
                                "anchorCell": {
                                    "sheetId": dashboard_sheet_id,
                                    "rowIndex": 0,
                                    "columnIndex": 7,
                                },
                                "widthPixels": 640,
                                "heightPixels": 360,
                            }
                        },
                    }
                }
            }
        )
    if month_count:
        requests.append(
            {
                "addChart": {
                    "chart": {
                        "spec": {
                            "title": "Pemasukan dan Pengeluaran Bulanan",
                            "basicChart": {
                                "chartType": "COLUMN",
                                "legendPosition": "BOTTOM_LEGEND",
                                "domains": [
                                    {
                                        "domain": {
                                            "sourceRange": {
                                                "sources": [
                                                    {
                                                        "sheetId": dashboard_sheet_id,
                                                        "startRowIndex": 1,
                                                        "endRowIndex": month_count + 1,
                                                        "startColumnIndex": 3,
                                                        "endColumnIndex": 4,
                                                    }
                                                ]
                                            }
                                        }
                                    }
                                ],
                                "series": [
                                    {
                                        "series": {
                                            "sourceRange": {
                                                "sources": [
                                                    {
                                                        "sheetId": dashboard_sheet_id,
                                                        "startRowIndex": 1,
                                                        "endRowIndex": month_count + 1,
                                                        "startColumnIndex": 4,
                                                        "endColumnIndex": 5,
                                                    }
                                                ]
                                            }
                                        },
                                        "targetAxis": "LEFT_AXIS",
                                    },
                                    {
                                        "series": {
                                            "sourceRange": {
                                                "sources": [
                                                    {
                                                        "sheetId": dashboard_sheet_id,
                                                        "startRowIndex": 1,
                                                        "endRowIndex": month_count + 1,
                                                        "startColumnIndex": 5,
                                                        "endColumnIndex": 6,
                                                    }
                                                ]
                                            }
                                        },
                                        "targetAxis": "LEFT_AXIS",
                                    },
                                ],
                            },
                        },
                        "position": {
                            "overlayPosition": {
                                "anchorCell": {
                                    "sheetId": dashboard_sheet_id,
                                    "rowIndex": 20,
                                    "columnIndex": 7,
                                },
                                "widthPixels": 640,
                                "heightPixels": 360,
                            }
                        },
                    }
                }
            }
        )
    return requests


def sync_google_sheets() -> bool:
    """Replace the shared spreadsheet snapshot and refresh its embedded charts."""
    settings = _google_sheets_settings()
    if settings is None:
        return False

    spreadsheet_id, credentials_file, credentials_json = settings
    try:
        import gspread
        from google.auth.exceptions import GoogleAuthError

        if credentials_file:
            client = gspread.service_account(filename=credentials_file)
        else:
            credentials_info = json.loads(credentials_json)
            client = gspread.service_account_from_dict(credentials_info)

        spreadsheet = client.open_by_key(spreadsheet_id)
        records = _load_all_records_for_google_sheets()
        transaction_rows, dashboard_rows = _google_sheets_tables(records)
        try:
            transactions_sheet = spreadsheet.worksheet("Transaksi")
        except gspread.exceptions.WorksheetNotFound:
            transactions_sheet = spreadsheet.add_worksheet(
                title="Transaksi", rows=1000, cols=10
            )
        try:
            dashboard_sheet = spreadsheet.worksheet("Dashboard")
        except gspread.exceptions.WorksheetNotFound:
            dashboard_sheet = spreadsheet.add_worksheet(
                title="Dashboard", rows=1000, cols=12
            )

        if (
            transactions_sheet.row_count < len(transaction_rows)
            or transactions_sheet.col_count < 10
        ):
            transactions_sheet.resize(
                rows=max(transactions_sheet.row_count, len(transaction_rows)),
                cols=max(transactions_sheet.col_count, 10),
            )
        if (
            dashboard_sheet.row_count < len(dashboard_rows)
            or dashboard_sheet.col_count < 6
        ):
            dashboard_sheet.resize(
                rows=max(dashboard_sheet.row_count, len(dashboard_rows)),
                cols=max(dashboard_sheet.col_count, 6),
            )
        transactions_sheet.clear()
        transactions_sheet.update(
            range_name="A1",
            values=transaction_rows,
            value_input_option="RAW",
        )
        dashboard_sheet.clear()
        dashboard_sheet.update(
            range_name="A1",
            values=dashboard_rows,
            value_input_option="RAW",
        )

        metadata = spreadsheet.fetch_sheet_metadata(
            {
                "fields": (
                    "sheets(properties(sheetId,title),charts(chartId))"
                )
            }
        )
        dashboard_metadata = next(
            sheet["properties"]
            for sheet in metadata["sheets"]
            if sheet["properties"]["title"] == "Dashboard"
        )
        existing_chart_ids = [
            chart["chartId"]
            for sheet in metadata["sheets"]
            if sheet["properties"]["title"] == "Dashboard"
            for chart in sheet.get("charts", [])
        ]
        category_count = sum(
            1
            for row in dashboard_rows[1:]
            if row[0] and row[1] is not None
        )
        month_count = sum(1 for row in dashboard_rows[1:] if row[3])
        chart_requests = _google_sheets_chart_requests(
            int(dashboard_metadata["sheetId"]),
            category_count,
            month_count,
            existing_chart_ids,
        )
        if chart_requests:
            spreadsheet.batch_update({"requests": chart_requests})
    except (
        GoogleAuthError,
        gspread.exceptions.GSpreadException,
        OSError,
        ValueError,
        KeyError,
    ) as exc:
        raise GoogleSheetsSyncError(
            f"Gagal menyinkronkan data ke Google Sheets: {exc}"
        ) from exc
    return True


def _sync_google_sheets_after_change() -> None:
    try:
        if sync_google_sheets():
            st.session_state["google_sheets_sync_error"] = ""
    except GoogleSheetsSyncError as exc:
        st.session_state["google_sheets_sync_error"] = str(exc)


@st.cache_data(ttl=3600, show_spinner=False)
def get_idr_rate(currency: str) -> float:
    """Fetch the live exchange rate from one currency to Indonesian rupiah."""
    currency = currency.strip().upper()
    if currency == "IDR":
        return 1.0
    try:
        response = requests.get(
            EXCHANGE_RATE_URL.format(currency=currency), timeout=12
        )
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as exc:
        raise RuntimeError(f"Gagal mengambil kurs {currency}: {exc}") from exc
    except ValueError as exc:
        raise RuntimeError("ExchangeRate-API mengirim respons yang tidak valid.") from exc
    if payload.get("result") != "success":
        raise RuntimeError(
            f"ExchangeRate-API menolak permintaan mata uang {currency}."
        )
    rate = payload.get("rates", {}).get("IDR")
    if not isinstance(rate, (int, float)) or rate <= 0:
        raise RuntimeError(f"Kurs IDR untuk {currency} tidak tersedia.")
    return float(rate)


def convert_to_idr(amount: float, currency: str) -> tuple[float, float]:
    """Convert an amount to IDR and return (converted amount, exchange rate)."""
    rate = get_idr_rate(currency)
    return amount * rate, rate


def _initialize_state() -> None:
    defaults = {
        "user": None,
        "transactions": [],
        "undo_stack": [],
        "incomes": [],
        "income_undo_stack": [],
        "ai_analysis": "",
        "ai_chat": [],
        "last_exchange_rate": None,
        "google_sheets_sync_error": "",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _apply_ui_styles() -> None:
    st.markdown(
        """
        <style>
        :root {
            --smart-ink: #172033;
            --smart-muted: #64748b;
            --smart-primary: #176b5b;
            --smart-border: #e2e8f0;
            --smart-surface: #ffffff;
        }
        [data-testid="stAppViewContainer"] {
            background: #f6f8fb;
            color: var(--smart-ink);
        }
        [data-testid="stHeader"] {
            background: transparent;
        }
        [data-testid="stMainBlockContainer"] {
            max-width: 1180px;
            padding-top: 2rem;
            padding-bottom: 3rem;
        }
        [data-testid="stSidebar"] > div:first-child {
            background: #eef3f6;
            border-right: 1px solid var(--smart-border);
        }
        h1, h2, h3 {
            color: var(--smart-ink);
            letter-spacing: -0.025em;
        }
        [data-testid="stMetric"] {
            background: var(--smart-surface);
            border: 1px solid var(--smart-border);
            border-radius: 14px;
            padding: 1rem 1.1rem;
            box-shadow: 0 2px 8px rgba(15, 23, 42, 0.035);
        }
        [data-testid="stMetricLabel"] {
            color: var(--smart-muted);
        }
        [data-testid="stMain"] [data-testid="stMetricValue"] > div,
        [data-testid="stMain"] [data-testid="stMetricValue"] p {
            font-size: clamp(0.82rem, 2vw, 1.35rem) !important;
            line-height: 1.2;
            white-space: nowrap !important;
            overflow: visible !important;
            text-overflow: clip !important;
        }
        [data-testid="stForm"], [data-testid="stExpander"] {
            background: var(--smart-surface);
            border: 1px solid var(--smart-border);
            border-radius: 14px;
        }
        [data-testid="stForm"] {
            padding: 1.25rem;
        }
        [data-testid="stButton"] button,
        [data-testid="stFormSubmitButton"] button,
        [data-testid="stDownloadButton"] button {
            border-radius: 10px;
            min-height: 2.7rem;
            font-weight: 600;
        }
        [data-testid^="stBaseButton-primary"] {
            background: var(--smart-primary);
            border-color: var(--smart-primary);
            color: #ffffff;
        }
        [data-testid^="stBaseButton-primary"]:hover {
            background: #105447;
            border-color: #105447;
            color: #ffffff;
        }
        [data-testid="stTabs"] button {
            font-weight: 600;
        }
        [data-testid="stTabs"] button[aria-selected="true"] {
            color: var(--smart-primary);
        }
        [data-testid="stAlert"] {
            border-radius: 12px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


# --- Router aplikasi: menyediakan layanan bersama untuk modul halaman ---
PAGE_SERVICES = SimpleNamespace(
    DATABASE_ERRORS=DATABASE_ERRORS,
    APPLICATION_DATABASE_ERRORS=APPLICATION_DATABASE_ERRORS,
    PASSWORD_ITERATIONS=PASSWORD_ITERATIONS,
    PASSWORD_SALT_BYTES=PASSWORD_SALT_BYTES,
    _connect_database=_connect_database,
    load_user_records=load_user_records,
    save_user_records=save_user_records,
    CATEGORIES=CATEGORIES,
    CURRENCIES=CURRENCIES,
    _sync_google_sheets_after_change=_sync_google_sheets_after_change,
    convert_to_idr=convert_to_idr,
    delete_user_record=delete_user_record,
    get_idr_rate=get_idr_rate,
)


def _hash_password(password: str, salt: bytes) -> bytes:
    return auth_page._hash_password(password, salt, PAGE_SERVICES)


def register_user(username: str, password: str) -> int:
    return auth_page.register_user(username, password, PAGE_SERVICES)


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    return auth_page.authenticate_user(username, password, PAGE_SERVICES)


# --- Entry point: autentikasi, navigasi, dan pemilihan halaman aktif ---
def main() -> None:
    st.set_page_config(
        page_title=APP_TITLE,
        page_icon="💰",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _apply_ui_styles()
    _initialize_state()
    try:
        initialize_database()
    except APPLICATION_DATABASE_ERRORS as exc:
        if DB_ENGINE == "mysql":
            st.error(
                "Tidak dapat menghubungkan aplikasi ke MySQL. Untuk langsung "
                "menggunakan aplikasi tanpa konfigurasi server, hapus "
                "SMARTSPEND_DB_ENGINE atau atur ke `sqlite`, lalu mulai ulang "
                f"Streamlit. Detail: {exc}"
            )
        else:
            st.error(f"Gagal menyiapkan database lokal: {exc}")
        return
    st.title(APP_TITLE)
    st.caption(
        "Pencatatan pemasukan, pengeluaran, dan perencanaan keuangan pribadi."
    )
    if not st.session_state.user:
        auth_page.render_page(PAGE_SERVICES)
        return
    for key in (
        "login_password",
        "register_password",
        "register_password_confirm",
        "login_username",
        "register_username",
    ):
        if key in st.session_state:
            del st.session_state[key]
    with st.sidebar:
        st.markdown("### SmartSpend AI")
        st.caption("Pencatatan keuangan yang lebih terarah")
        st.divider()
        st.subheader(f"Halo, {st.session_state.user['username']}")
        if _google_sheets_settings() is None:
            st.caption("Google Sheets belum dikonfigurasi.")
        else:
            st.caption("Google Sheets tersinkron otomatis saat data berubah.")
        if st.session_state.google_sheets_sync_error:
            st.error(st.session_state.google_sheets_sync_error)
        page = st.radio(
            "Navigasi",
            [
                "Ringkasan",
                "Pengeluaran",
                "Pemasukan",
                "AI & Laporan",
            ],
            help="Pilih halaman untuk mencatat atau melihat kondisi keuangan.",
        )
        page_guidance = {
            "Ringkasan": "Gambaran pemasukan, pengeluaran, dan pola belanja.",
            "Pengeluaran": "Catat, impor, cari, dan batalkan pengeluaran.",
            "Pemasukan": "Catat sumber uang yang Anda terima.",
            "AI & Laporan": "Minta saran dan unduh laporan Excel/PDF.",
        }
        st.caption(page_guidance[page])
        st.divider()
        with st.expander("Status catatan"):
            st.metric("Pemasukan", len(st.session_state.incomes))
            st.metric("Pengeluaran", len(st.session_state.transactions))
            st.caption("Catatan diisolasi berdasarkan akun yang sedang masuk.")
        if st.button("Keluar", use_container_width=True):
            st.session_state.user = None
            st.session_state.transactions = []
            st.session_state.undo_stack = []
            st.session_state.incomes = []
            st.session_state.income_undo_stack = []
            st.session_state.ai_analysis = ""
            st.session_state.ai_chat = []
            st.session_state.last_exchange_rate = None
            for key in (
                "login_password",
                "register_password",
                "register_password_confirm",
                "login_username",
                "register_username",
                "gemini_api_key_input",
                "ai_question",
                "ai_provider",
                "transaction_search",
                "transaction_category_filter",
                "transaction_sort",
                "filter_start_date",
                "filter_end_date",
                "expense_date",
                "expense_amount",
                "expense_currency",
                "expense_category",
                "expense_description",
                "income_date",
                "income_amount",
                "income_currency",
                "income_source",
                "income_description",
            ):
                if key in st.session_state:
                    del st.session_state[key]
            st.rerun()
    if page == "Pengeluaran":
        expenses_page.render_page(PAGE_SERVICES)
    elif page == "Pemasukan":
        income_page.render_page(PAGE_SERVICES)
    elif page == "Ringkasan":
        dashboard_page.render_page(PAGE_SERVICES)
    else:
        ai_reports_page.render_page(PAGE_SERVICES)


if __name__ == "__main__":
    main()
