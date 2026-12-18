import re
import sqlite3
import tempfile
import unittest
import zlib
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd
import requests

from merge_sort import merge_sort
from halaman_5_ai_laporan import get_gemini_api_key
from SmartSpend import (
    _make_excel_report,
    _make_pdf_report,
    ask_gemini,
    DatabaseConnection,
    authenticate_user,
    answer_local_question,
    category_totals,
    convert_to_idr,
    delete_user_record,
    filter_transactions,
    initialize_database,
    load_user_records,
    migrate_legacy_sqlite,
    _google_sheets_chart_requests,
    _google_sheets_tables,
    _load_all_records_for_google_sheets,
    normalize_import_rows,
    local_financial_analysis,
    parse_amount,
    register_user,
    save_user_records,
    sort_transactions,
    sync_google_sheets,
    transaction_summary,
    undo_last_transaction,
)


class MergeSortTests(unittest.TestCase):
    def test_sorts_by_key_in_both_directions_and_preserves_equal_item_order(self) -> None:
        items = [
            {"name": "first", "value": 2},
            {"name": "second", "value": 1},
            {"name": "third", "value": 2},
        ]

        ascending = merge_sort(items, key=lambda item: item["value"])
        descending = merge_sort(items, key=lambda item: item["value"], reverse=True)

        self.assertEqual(
            [item["name"] for item in ascending],
            ["second", "first", "third"],
        )
        self.assertEqual(
            [item["name"] for item in descending],
            ["first", "third", "second"],
        )
        self.assertEqual([item["name"] for item in items], ["first", "second", "third"])

    def test_sorts_empty_and_single_item_iterables(self) -> None:
        self.assertEqual(merge_sort([]), [])
        self.assertEqual(merge_sort([4]), [4])


def make_transaction(
    transaction_id: str, day: str, amount: float, category: str, description: str
) -> dict:
    return {
        "id": transaction_id,
        "date": day,
        "original_amount": amount,
        "currency": "IDR",
        "exchange_rate": 1.0,
        "amount_idr": amount,
        "category": category,
        "description": description,
    }


class FakeMySQLCursor:
    def execute(self, query, parameters):
        self.query = query
        self.parameters = parameters


class FakeMySQLConnection:
    def cursor(self):
        self.last_cursor = FakeMySQLCursor()
        return self.last_cursor


class SmartSpendCoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.transactions = [
            make_transaction("1", "2026-11-20", 50000, "Makanan", "Makan siang"),
            make_transaction("2", "2026-11-21", 100000, "Belanja", "Buku"),
            make_transaction("3", "2026-11-22", 25000, "Makanan", "Kopi"),
        ]

    def test_category_totals_aggregate_using_category(self) -> None:
        self.assertEqual(
            category_totals(self.transactions),
            {"Makanan": 75000.0, "Belanja": 100000.0},
        )

    def test_sorting_returns_largest_amount_first(self) -> None:
        sorted_items = sort_transactions(self.transactions)
        self.assertEqual([item["id"] for item in sorted_items], ["2", "1", "3"])
        self.assertEqual([item["id"] for item in self.transactions], ["1", "2", "3"])

    def test_search_category_and_inclusive_date_filter(self) -> None:
        results = filter_transactions(
            self.transactions,
            keyword="MAKAN",
            category="Makanan",
            start_date=date(2026, 11, 20),
            end_date=date(2026, 11, 20),
        )
        self.assertEqual([item["id"] for item in results], ["1"])

    def test_undo_pops_latest_added_transaction(self) -> None:
        stack = ["1", "2", "3"]
        removed = undo_last_transaction(self.transactions, stack)
        self.assertEqual(removed["id"], "3")
        self.assertEqual(stack, ["1", "2"])
        self.assertEqual([item["id"] for item in self.transactions], ["1", "2"])

    def test_amount_parser_handles_indonesian_and_international_formats(self) -> None:
        self.assertEqual(parse_amount("Rp 1.500.000"), 1500000)
        self.assertEqual(parse_amount("1.234,50"), 1234.5)
        self.assertEqual(parse_amount("1,234.50"), 1234.5)

    def test_currency_conversion_uses_exchange_rate(self) -> None:
        from unittest.mock import patch

        with patch("SmartSpend.get_idr_rate", return_value=16000.0):
            self.assertEqual(convert_to_idr(2.5, "USD"), (40000.0, 16000.0))

    def test_mysql_adapter_uses_driver_parameter_placeholders(self) -> None:
        raw_connection = FakeMySQLConnection()
        database = DatabaseConnection(raw_connection, "mysql")
        database.execute(
            "SELECT id FROM users WHERE username = ? AND id = ?", ("edbert", 4)
        )
        self.assertEqual(
            raw_connection.last_cursor.query,
            "SELECT id FROM users WHERE username = %s AND id = %s",
        )
        self.assertEqual(
            raw_connection.last_cursor.parameters, ("edbert", 4)
        )

    def test_import_normalizes_aliases_and_defaults(self) -> None:
        imported = normalize_import_rows(
            pd.DataFrame(
                {
                    "Tanggal": ["2026-11-24"],
                    "Nominal": ["1.500.000"],
                    "Kategori": ["Makanan"],
                }
            )
        )
        self.assertEqual(len(imported), 1)
        self.assertEqual(imported[0]["date"], "2026-11-24")
        self.assertEqual(imported[0]["original_amount"], 1500000)
        self.assertEqual(imported[0]["currency"], "IDR")
        self.assertEqual(imported[0]["category"], "Makanan")

    def test_import_rejects_invalid_rows(self) -> None:
        with self.assertRaisesRegex(ValueError, "Baris 2"):
            normalize_import_rows(
                pd.DataFrame({"tanggal": ["bukan tanggal"], "nominal": ["1000"]})
            )

    def test_analysis_context_omits_personal_descriptions(self) -> None:
        summary = transaction_summary(self.transactions)
        self.assertIn("Jumlah pengeluaran: 3", summary)
        self.assertIn("Total pengeluaran: Rp175,000", summary)
        self.assertNotIn("Makan siang", summary)

    def test_gemini_receives_latest_question_and_structured_chat_history(self) -> None:
        response = Mock()
        response.json.return_value = {
            "candidates": [
                {"content": {"parts": [{"text": "Jawaban sesuai pertanyaan."}]}}
            ]
        }
        with patch("halaman_5_ai_laporan.requests.post", return_value=response) as post:
            answer = ask_gemini(
                "Konteks keuangan\nPertanyaan: Berapa untuk Makanan?",
                api_key="test-key",
                history=[("user", "Pertanyaan lama"), ("assistant", "Jawaban lama")],
            )

        self.assertEqual(answer, "Jawaban sesuai pertanyaan.")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(
            [item["role"] for item in payload["contents"]],
            ["user", "model", "user"],
        )
        self.assertEqual(
            payload["contents"][-1]["parts"][0]["text"],
            "Konteks keuangan\nPertanyaan: Berapa untuk Makanan?",
        )
        self.assertIn("pertanyaan terbaru", payload["systemInstruction"]["parts"][0]["text"])
        self.assertEqual(
            post.call_args.args[0],
            "https://generativelanguage.googleapis.com/v1beta/models/"
            "gemini-3.5-flash-lite:generateContent",
        )
        self.assertEqual(
            post.call_args.kwargs["headers"], {"x-goog-api-key": "test-key"}
        )
        self.assertEqual(
            payload["generationConfig"],
            {
                "maxOutputTokens": 1024,
                "thinkingConfig": {"thinkingLevel": "minimal"},
            },
        )
        self.assertEqual(post.call_args.kwargs["timeout"], (10, 30))

    def test_gemini_timeout_has_a_clear_error_message(self) -> None:
        with patch(
            "halaman_5_ai_laporan.requests.post",
            side_effect=requests.Timeout("read timed out"),
        ):
            with self.assertRaisesRegex(RuntimeError, "terlalu lama merespons"):
                ask_gemini("Pertanyaan", api_key="test-key")

    def test_gemini_invalid_key_has_actionable_error(self) -> None:
        response = Mock()
        response.ok = False
        response.status_code = 401
        response.json.return_value = {
            "error": {"message": "API key not valid."}
        }
        with patch("halaman_5_ai_laporan.requests.post", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "Buat API key baru"):
                ask_gemini("Pertanyaan", api_key="invalid-key")

    def test_gemini_requires_an_api_key(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with patch("halaman_5_ai_laporan.dotenv_values", return_value={}):
                with patch("halaman_5_ai_laporan.st.secrets", {}):
                    with self.assertRaisesRegex(RuntimeError, "Gemini API key"):
                        ask_gemini("Pertanyaan")

    def test_gemini_api_key_uses_environment_before_streamlit_secrets(self) -> None:
        with patch("halaman_5_ai_laporan.dotenv_values", return_value={}):
            with patch.dict("os.environ", {"GEMINI_API_KEY": "env-key"}, clear=True):
                with patch(
                    "halaman_5_ai_laporan.st.secrets",
                    {"GEMINI_API_KEY": "streamlit-key"},
                ):
                    self.assertEqual(get_gemini_api_key(), "env-key")

    def test_gemini_api_key_reads_streamlit_secrets(self) -> None:
        with patch("halaman_5_ai_laporan.dotenv_values", return_value={}):
            with patch.dict("os.environ", {}, clear=True):
                with patch(
                    "halaman_5_ai_laporan.st.secrets",
                    {"GEMINI_API_KEY": "streamlit-key"},
                ):
                    self.assertEqual(get_gemini_api_key(), "streamlit-key")

    def test_gemini_api_key_prefers_local_env_file(self) -> None:
        with patch(
            "halaman_5_ai_laporan.dotenv_values",
            return_value={"GEMINI_API_KEY": "file-key"},
        ):
            with patch.dict("os.environ", {"GEMINI_API_KEY": "old-env-key"}):
                self.assertEqual(get_gemini_api_key(), "file-key")

    def test_local_analysis_provides_grounded_saving_suggestion(self) -> None:
        analysis = local_financial_analysis(self.transactions)
        self.assertIn("Rp175,000", analysis)
        self.assertIn("Belanja", analysis)
        self.assertIn("Rp10,000", analysis)
        self.assertIn("bukan model generatif", analysis)

    def test_local_chat_answers_category_and_total_questions(self) -> None:
        category_answer = answer_local_question("Berapa untuk Makanan?", self.transactions)
        total_answer = answer_local_question("Berapa total pengeluaran?", self.transactions)
        self.assertIn("Rp75,000", category_answer)
        self.assertIn("2 transaksi", category_answer)
        self.assertIn("Rp175,000", total_answer)

    def test_local_analysis_includes_income_and_net_cash_flow(self) -> None:
        incomes = [
            {
                "id": "income-1",
                "date": "2026-11-20",
                "original_amount": 200000,
                "currency": "IDR",
                "exchange_rate": 1.0,
                "amount_idr": 200000,
                "category": "Beasiswa",
                "description": "",
            }
        ]
        analysis = local_financial_analysis(self.transactions, incomes)
        answer = answer_local_question("Berapa sisa saldo?", self.transactions, incomes)
        self.assertIn("Rp200,000", analysis)
        self.assertIn("Rp25,000", analysis)
        self.assertIn("Rp25,000", answer)

    def test_accounts_hash_passwords_and_isolate_financial_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "SmartSpend.DATABASE_PATH", Path(directory) / "accounts.sqlite3"
            ), patch("SmartSpend.DB_ENGINE", "sqlite"):
                initialize_database()
                first_user_id = register_user("pengguna", "kataSandiAman1")
                second_user_id = register_user("pengguna2", "kataSandiAman2")
                self.assertIsNone(authenticate_user("PENGGUNA", "salah-password"))
                self.assertEqual(
                    authenticate_user("PENGGUNA", "kataSandiAman1")["id"],
                    first_user_id,
                )
                with self.assertRaisesRegex(ValueError, "minimal 8 karakter"):
                    register_user("akunbaru", "123")

                first_record = make_transaction(
                    "expense-first", "2026-11-20", 50000, "Makanan", "Makan"
                )
                income = make_transaction(
                    "income-first", "2026-11-20", 200000, "Gaji", "Gaji bulanan"
                )
                save_user_records(first_user_id, [first_record], "expense")
                save_user_records(second_user_id, [income], "income")

                self.assertEqual(
                    [item["id"] for item in load_user_records(first_user_id, "expense")],
                    ["expense-first"],
                )
                self.assertEqual(load_user_records(first_user_id, "income"), [])
                self.assertEqual(
                    [item["id"] for item in load_user_records(second_user_id, "income")],
                    ["income-first"],
                )
                self.assertFalse(
                    delete_user_record(second_user_id, "expense-first", "expense")
                )
                self.assertEqual(
                    len(load_user_records(first_user_id, "expense")), 1
                )

    def test_google_sheets_export_includes_all_accounts_and_chart_data(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "SmartSpend.DATABASE_PATH", Path(directory) / "accounts.sqlite3"
            ), patch("SmartSpend.DB_ENGINE", "sqlite"):
                initialize_database()
                first_user_id = register_user("pengguna", "kataSandiAman1")
                second_user_id = register_user("pengguna2", "kataSandiAman2")
                save_user_records(
                    first_user_id,
                    [
                        make_transaction(
                            "expense-nov",
                            "2026-11-20",
                            50000,
                            "Makanan",
                            "Makan siang",
                        )
                    ],
                    "expense",
                )
                save_user_records(
                    second_user_id,
                    [
                        make_transaction(
                            "income-nov",
                            "2026-11-21",
                            80000,
                            "Gaji",
                            "Gaji bulanan",
                        )
                    ],
                    "income",
                )
                save_user_records(
                    first_user_id,
                    [
                        make_transaction(
                            "expense-dec",
                            "2026-12-01",
                            10000,
                            "Makanan",
                            "Sarapan",
                        )
                    ],
                    "expense",
                )

                records = _load_all_records_for_google_sheets()
                transaction_rows, dashboard_rows = _google_sheets_tables(records)
                self.assertEqual(len(transaction_rows), 4)
                self.assertEqual(
                    {row[0] for row in transaction_rows[1:]},
                    {"pengguna", "pengguna2"},
                )
                self.assertNotIn(
                    "password_hash",
                    {value for row in transaction_rows for value in row},
                )
                self.assertEqual(dashboard_rows[1][0:2], ["Makanan", 60000.0])
                self.assertEqual(dashboard_rows[1][3], "2026-11")
                self.assertEqual(dashboard_rows[2][3], "2026-12")

                chart_requests = _google_sheets_chart_requests(42, 1, 2, [])
                monthly_chart = chart_requests[1]["addChart"]["chart"]["spec"]
                monthly_domain = monthly_chart["basicChart"]["domains"][0][
                    "domain"
                ]["sourceRange"]["sources"][0]
                self.assertEqual(monthly_domain["startRowIndex"], 1)
                self.assertEqual(monthly_domain["endRowIndex"], 3)

    def test_google_sheets_sync_replaces_data_and_refreshes_charts(self) -> None:
        class FakeWorksheet:
            def __init__(self) -> None:
                self.values = []
                self.cleared = False
                self.row_count = 1000
                self.col_count = 10

            def clear(self) -> None:
                self.cleared = True

            def update(self, **kwargs) -> None:
                self.values = kwargs["values"]

            def resize(self, rows: int, cols: int) -> None:
                self.row_count = rows
                self.col_count = cols

        class FakeSpreadsheet:
            def __init__(self) -> None:
                self.sheets = {
                    "Transaksi": FakeWorksheet(),
                    "Dashboard": FakeWorksheet(),
                }
                self.chart_requests = []
                self.metadata_fields = ""

            def worksheet(self, title: str) -> FakeWorksheet:
                return self.sheets[title]

            def fetch_sheet_metadata(self, params) -> dict:
                self.metadata_fields = params["fields"]
                return {
                    "sheets": [
                        {"properties": {"title": "Transaksi", "sheetId": 1}},
                        {
                            "properties": {"title": "Dashboard", "sheetId": 2},
                            "charts": [{"chartId": 7}],
                        },
                    ]
                }

            def batch_update(self, body: dict) -> None:
                self.chart_requests = body["requests"]

        class FakeClient:
            def __init__(self, spreadsheet: FakeSpreadsheet) -> None:
                self.spreadsheet = spreadsheet

            def open_by_key(self, spreadsheet_id: str) -> FakeSpreadsheet:
                self.asserted_spreadsheet_id = spreadsheet_id
                return self.spreadsheet

        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "SmartSpend.DATABASE_PATH", Path(directory) / "accounts.sqlite3"
            ), patch("SmartSpend.DB_ENGINE", "sqlite"):
                initialize_database()
                user_id = register_user("pengguna", "kataSandiAman1")
                save_user_records(
                    user_id,
                    [
                        make_transaction(
                            "expense-1",
                            "2026-11-20",
                            50000,
                            "Makanan",
                            "Makan siang",
                        )
                    ],
                    "expense",
                )
                spreadsheet = FakeSpreadsheet()
                client = FakeClient(spreadsheet)
                with patch.dict(
                    "os.environ",
                    {
                        "SMARTSPEND_GOOGLE_SHEETS_ID": "sheet-id",
                        "SMARTSPEND_GOOGLE_SERVICE_ACCOUNT_FILE": "service.json",
                    },
                ), patch("gspread.service_account", return_value=client):
                    self.assertTrue(sync_google_sheets())

                self.assertTrue(spreadsheet.sheets["Transaksi"].cleared)
                self.assertEqual(
                    spreadsheet.sheets["Transaksi"].values[1][1], "expense-1"
                )
                self.assertEqual(client.asserted_spreadsheet_id, "sheet-id")
                self.assertIn("charts(chartId)", spreadsheet.metadata_fields)
                self.assertEqual(
                    spreadsheet.chart_requests[0],
                    {"deleteEmbeddedObject": {"objectId": 7}},
                )
                self.assertEqual(
                    sum(
                        "addChart" in request
                        for request in spreadsheet.chart_requests
                    ),
                    2,
                )

    def test_sqlite_to_mysql_migration_preserves_data_and_runs_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source_path = Path(directory) / "legacy.sqlite3"
            target_path = Path(directory) / "target.sqlite3"
            source = sqlite3.connect(source_path)
            source.executescript(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE financial_records (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    date TEXT NOT NULL,
                    original_amount REAL NOT NULL,
                    currency TEXT NOT NULL,
                    exchange_rate REAL NOT NULL,
                    amount_idr REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL
                );
                """
            )
            source.execute(
                "INSERT INTO users VALUES (?, ?, ?, ?)",
                (7, "legacy_user", b"salt" * 4, b"hash" * 8),
            )
            source.execute(
                "INSERT INTO financial_records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "legacy-record",
                    7,
                    "income",
                    "2026-11-25",
                    500000,
                    "IDR",
                    1,
                    500000,
                    "Gaji",
                    "Migrated income",
                ),
            )
            source.commit()
            source.close()

            target = sqlite3.connect(target_path)
            target.executescript(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    username TEXT NOT NULL,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL
                );
                CREATE TABLE financial_records (
                    sequence_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT NOT NULL UNIQUE,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    date TEXT NOT NULL,
                    original_amount REAL NOT NULL,
                    currency TEXT NOT NULL,
                    exchange_rate REAL NOT NULL,
                    amount_idr REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL
                );
                CREATE TABLE migration_state (
                    source_hash TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL
                );
                """
            )
            target.commit()
            target.close()

            @contextmanager
            def target_connection():
                connection = sqlite3.connect(target_path)
                connection.row_factory = sqlite3.Row
                try:
                    yield DatabaseConnection(connection, "sqlite")
                    connection.commit()
                except Exception:
                    connection.rollback()
                    raise
                finally:
                    connection.close()

            with patch("SmartSpend.DB_ENGINE", "mysql"), patch(
                "SmartSpend._connect_database", target_connection
            ):
                migrated_count = migrate_legacy_sqlite(source_path)
                repeated_count = migrate_legacy_sqlite(source_path)

            target = sqlite3.connect(target_path)
            migrated_user = target.execute(
                "SELECT username, password_salt, password_hash FROM users"
            ).fetchone()
            migrated_record = target.execute(
                "SELECT id, kind, amount_idr, description FROM financial_records"
            ).fetchone()
            migration_count = target.execute(
                "SELECT COUNT(*) FROM migration_state"
            ).fetchone()[0]
            target.close()
            self.assertEqual(migrated_count, 2)
            self.assertEqual(repeated_count, 0)
            self.assertEqual(migrated_user, ("legacy_user", b"salt" * 4, b"hash" * 8))
            self.assertEqual(
                migrated_record, ("legacy-record", "income", 500000, "Migrated income")
            )
            self.assertEqual(migration_count, 1)
            self.assertTrue(source_path.exists())

    def test_excel_report_contains_required_sheets_and_rows(self) -> None:
        from io import BytesIO

        from openpyxl import load_workbook

        incomes = [
            make_transaction("income-1", "2026-11-24", 300000, "Gaji", "Gaji bulanan")
        ]
        workbook = load_workbook(
            BytesIO(_make_excel_report(self.transactions, "Saran hemat", incomes))
        )
        self.assertEqual(
            workbook.sheetnames,
            ["Transaksi", "Pemasukan", "Rekap Kategori", "Analisis AI"],
        )
        self.assertEqual(workbook["Transaksi"].max_row, 4)
        self.assertEqual(workbook["Pemasukan"].max_row, 2)
        self.assertEqual(workbook["Pemasukan"]["E2"].value, 300000)
        self.assertEqual(workbook["Analisis AI"]["A2"].value, "Saran hemat")

    def test_pdf_report_produces_a_valid_pdf_file(self) -> None:
        incomes = [
            make_transaction("income-1", "2026-11-24", 300000, "Gaji", "Gaji bulanan")
        ]
        report = _make_pdf_report(self.transactions, "Saran hemat", incomes)
        self.assertTrue(report.startswith(b"%PDF-"))
        content_streams = re.findall(
            rb"stream\r?\n(.*?)\r?\nendstream", report, flags=re.DOTALL
        )
        self.assertTrue(content_streams)
        page_content = b"\n".join(zlib.decompress(stream) for stream in content_streams)
        self.assertIn(b"Rekap kategori", page_content)
        self.assertIn(b"Riwayat pemasukan", page_content)
        self.assertIn(b"Gaji bulanan", page_content)
        self.assertIn(b"Saran hemat", page_content)


if __name__ == "__main__":
    unittest.main()
