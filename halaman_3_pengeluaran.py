"""Halaman 3: Pengeluaran - pencatatan, impor, filter, dan undo."""

import io
import re
import uuid
from datetime import date, datetime
from typing import Any

import pandas as pd
import streamlit as st

from merge_sort import merge_sort


def render_page(services: Any) -> None:
    CATEGORIES = services.CATEGORIES
    CURRENCIES = services.CURRENCIES
    DATABASE_ERRORS = services.DATABASE_ERRORS
    _sync_google_sheets_after_change = services._sync_google_sheets_after_change
    convert_to_idr = services.convert_to_idr
    delete_user_record = services.delete_user_record
    get_idr_rate = services.get_idr_rate

    st.header("Pengeluaran")
    st.caption(
        "Catat pengeluaran satu per satu atau impor banyak transaksi dari CSV/XLSX. "
        "Nominal mata uang asing dikonversi ke rupiah saat disimpan."
    )
    # Form input menyimpan nominal asli dan nilai konversinya ke rupiah.
    with st.form("transaction_form", clear_on_submit=True):
        col1, col2 = st.columns(2)
        transaction_date = col1.date_input(
            "Tanggal transaksi", value=date.today(), key="expense_date"
        )
        amount = col2.number_input(
            "Nominal pengeluaran",
            min_value=0.01,
            value=10000.0,
            step=1000.0,
            key="expense_amount",
        )
        col3, col4 = st.columns(2)
        currency = col3.selectbox(
            "Mata uang", CURRENCIES, key="expense_currency"
        )
        category = col4.selectbox("Kategori", CATEGORIES, key="expense_category")
        description = st.text_input(
            "Deskripsi transaksi", max_chars=200, key="expense_description"
        )
        submitted = st.form_submit_button(
            "Simpan transaksi", type="primary", use_container_width=True
        )
    if submitted:
        try:
            amount_idr, exchange_rate = convert_to_idr(amount, currency)
            transaction = {
                "id": str(uuid.uuid4()),
                "date": transaction_date.isoformat(),
                "original_amount": float(amount),
                "currency": currency,
                "exchange_rate": exchange_rate,
                "amount_idr": amount_idr,
                "category": category,
                "description": description.strip(),
            }
            _add_transactions([transaction], services)
            st.success(
                f"Transaksi tersimpan: Rp{amount_idr:,.0f} "
                f"(kurs {currency}/IDR: {exchange_rate:,.4f})."
            )
        except RuntimeError as exc:
            st.error(str(exc))
        except DATABASE_ERRORS as exc:
            st.error(f"Gagal menyimpan transaksi: {exc}")

    # Pengguna dapat membatalkan catatan terbaru atau memeriksa kurs terkini.
    transactions = st.session_state.transactions
    undo_col, rate_col = st.columns([1, 2])
    with undo_col:
        if st.button(
            "Undo transaksi terakhir",
            disabled=not st.session_state.undo_stack,
            use_container_width=True,
        ):
            record_id = st.session_state.undo_stack[-1]
            try:
                deleted = delete_user_record(
                    int(st.session_state.user["id"]), record_id, "expense"
                )
                if not deleted:
                    st.error("Transaksi tidak ditemukan di akun ini.")
                else:
                    removed = undo_last_transaction(
                        st.session_state.transactions, st.session_state.undo_stack
                    )
                    if removed:
                        st.session_state.ai_analysis = ""
                        st.session_state.ai_chat = []
                        _sync_google_sheets_after_change()
                        st.success(
                            f"Transaksi {removed['date']} ({removed['category']}) "
                            "berhasil dibatalkan."
                        )
                        st.rerun()
            except DATABASE_ERRORS as exc:
                st.error(f"Gagal membatalkan transaksi: {exc}")
    with rate_col:
        rate_currency = st.selectbox(
            "Cek kurs mata uang ke IDR",
            [code for code in CURRENCIES if code != "IDR"],
            key="rate_currency",
        )
        if st.button("Perbarui kurs"):
            try:
                rate = get_idr_rate(rate_currency)
                st.session_state.last_exchange_rate = (
                    rate_currency,
                    rate,
                    datetime.now().strftime("%H:%M:%S"),
                )
            except RuntimeError as exc:
                st.error(str(exc))
        if st.session_state.last_exchange_rate:
            code, rate, updated = st.session_state.last_exchange_rate
            st.caption(f"1 {code} = Rp{rate:,.2f} (diperbarui {updated})")

    # Impor CSV/XLSX memetakan kolom, memvalidasi data, lalu mengonversi mata uang.
    with st.expander("Impor transaksi dari file", expanded=False):
        st.caption(
            "Gunakan CSV atau XLSX. Kolom tanggal dan nominal wajib; mata uang, "
            "kategori, dan deskripsi boleh disertakan."
        )
        uploaded_file = st.file_uploader(
            "Pilih file CSV atau XLSX",
            type=["csv", "xlsx"],
            help=(
                "Nama kolom yang dikenali: tanggal/date, nominal/amount, "
                "mata uang/currency, kategori/category, deskripsi/description."
            ),
        )
        if uploaded_file and st.button("Impor pengeluaran"):
            try:
                imported = normalize_import_rows(read_uploaded_file(uploaded_file))
                rates = {
                    code: get_idr_rate(code)
                    for code in merge_sort(
                        {item["currency"] for item in imported}
                    )
                }
                for item in imported:
                    item["exchange_rate"] = rates[item["currency"]]
                    item["amount_idr"] = (
                        item["original_amount"] * rates[item["currency"]]
                    )
                _add_transactions(imported, services)
                st.success(f"{len(imported)} transaksi berhasil diimpor.")
                st.rerun()
            except (RuntimeError, ValueError) as exc:
                st.error(str(exc))
            except DATABASE_ERRORS as exc:
                st.error(f"Gagal menyimpan transaksi impor: {exc}")

    # Riwayat dapat dicari, difilter berdasarkan kategori/tanggal, dan diurutkan.
    st.subheader("Riwayat pengeluaran")
    with st.expander("Cari, filter, dan urutkan", expanded=bool(transactions)):
        search_col, category_col, sort_col = st.columns([2, 1, 1])
        keyword = search_col.text_input(
            "Kata kunci deskripsi/kategori", key="transaction_search"
        )
        categories = ["Semua kategori"] + merge_sort(
            {str(item["category"]) for item in transactions}
        )
        selected_category = category_col.selectbox(
            "Kategori", categories, key="transaction_category_filter"
        )
        sort_labels = {
            "Nominal terbesar": "amount_desc",
            "Nominal terkecil": "amount_asc",
            "Tanggal terbaru": "date_desc",
            "Tanggal terlama": "date_asc",
        }
        selected_sort = sort_col.selectbox(
            "Urutkan", list(sort_labels), key="transaction_sort"
        )
        start_col, end_col = st.columns(2)
        start_date = start_col.date_input(
            "Dari tanggal", value=None, key="filter_start_date"
        )
        end_date = end_col.date_input(
            "Sampai tanggal", value=None, key="filter_end_date"
        )
    if start_date and end_date and start_date > end_date:
        st.error("Tanggal awal tidak boleh melewati tanggal akhir.")
        filtered = []
    else:
        filtered = filter_transactions(
            transactions,
            keyword=keyword,
            category=selected_category,
            start_date=start_date,
            end_date=end_date,
        )
    filtered = sort_transactions(filtered, sort_labels[selected_sort])
    st.caption(f"Menampilkan {len(filtered)} dari {len(transactions)} transaksi.")
    if filtered:
        table = pd.DataFrame(filtered).rename(
            columns={
                "date": "Tanggal",
                "original_amount": "Nominal asli",
                "currency": "Mata uang",
                "exchange_rate": "Kurs ke IDR",
                "amount_idr": "Nominal (IDR)",
                "category": "Kategori",
                "description": "Deskripsi",
            }
        )
        st.dataframe(
            table.drop(columns=["id"]),
            hide_index=True,
            use_container_width=True,
            column_config={
                "Nominal asli": st.column_config.NumberColumn(format="%.2f"),
                "Kurs ke IDR": st.column_config.NumberColumn(format="%.4f"),
                "Nominal (IDR)": st.column_config.NumberColumn(format="Rp%.0f"),
            },
        )
    else:
        st.info("Belum ada transaksi yang cocok. Tambahkan transaksi atau ubah filter.")


# --- Helper Pengeluaran: urutan, pencarian, undo, dan impor file ---

def sort_transactions(
    transactions: list[dict[str, Any]], sort_by: str = "amount_desc"
) -> list[dict[str, Any]]:
    """Sort transactions by amount or date, returning a new list."""
    sort_keys = {
        "amount_desc": lambda item: float(item["amount_idr"]),
        "amount_asc": lambda item: float(item["amount_idr"]),
        "date_desc": lambda item: str(item["date"]),
        "date_asc": lambda item: str(item["date"]),
    }
    if sort_by not in sort_keys:
        raise ValueError(f"Pilihan pengurutan tidak dikenal: {sort_by}")
    reverse = sort_by in {"amount_desc", "date_desc"}
    return merge_sort(transactions, key=sort_keys[sort_by], reverse=reverse)


def filter_transactions(
    transactions: list[dict[str, Any]],
    keyword: str = "",
    category: str = "Semua kategori",
    start_date: date | None = None,
    end_date: date | None = None,
) -> list[dict[str, Any]]:
    """Search descriptions and filter by category and inclusive date range."""
    normalized_keyword = keyword.strip().casefold()
    filtered = []
    for transaction in transactions:
        transaction_date = date.fromisoformat(str(transaction["date"]))
        if category != "Semua kategori" and transaction["category"] != category:
            continue
        if start_date is not None and transaction_date < start_date:
            continue
        if end_date is not None and transaction_date > end_date:
            continue
        searchable_text = (
            f"{transaction['description']} {transaction['category']}"
        ).casefold()
        if normalized_keyword and normalized_keyword not in searchable_text:
            continue
        filtered.append(transaction)
    return filtered


def undo_last_transaction(
    transactions: list[dict[str, Any]], undo_stack: list[str]
) -> dict[str, Any] | None:
    """Pop the most recently added transaction ID from the LIFO undo stack."""
    if not undo_stack:
        return None
    transaction_id = undo_stack.pop()
    for index in range(len(transactions) - 1, -1, -1):
        if transactions[index]["id"] == transaction_id:
            return transactions.pop(index)
    return None


def parse_amount(value: Any) -> float:
    """Parse common Indonesian and international amount formats."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        amount = float(value)
    else:
        text = str(value).strip().upper()
        text = re.sub(r"^(RP\.?|IDR)\s*", "", text)
        text = re.sub(r"\s+", "", text)
        if not text:
            raise ValueError("nominal kosong")
        if "." in text and "," in text:
            decimal_separator = "." if text.rfind(".") > text.rfind(",") else ","
            thousands_separator = "," if decimal_separator == "." else "."
            text = text.replace(thousands_separator, "")
            text = text.replace(decimal_separator, ".")
        elif "." in text or "," in text:
            separator = "." if "." in text else ","
            pieces = text.split(separator)
            if len(pieces) > 2:
                text = "".join(pieces)
            elif len(pieces[-1]) == 3 and pieces[-1].isdigit():
                text = "".join(pieces)
            else:
                text = separator.join(pieces) if separator == "." else ".".join(pieces)
        try:
            amount = float(text)
        except ValueError as exc:
            raise ValueError(f"nominal tidak valid: {value}") from exc
    if not pd.notna(amount) or amount <= 0:
        raise ValueError("nominal harus lebih besar dari 0")
    return amount


def _column_map(columns: list[Any]) -> dict[str, Any]:
    aliases = {
        "date": {
            "date",
            "tanggal",
            "transaction date",
            "transaction_date",
            "tgl",
        },
        "amount": {
            "amount",
            "nominal",
            "jumlah",
            "nilai",
            "original amount",
            "original_amount",
            "pengeluaran",
        },
        "currency": {
            "currency",
            "mata uang",
            "mata_uang",
            "matauang",
            "kode mata uang",
        },
        "category": {"category", "kategori", "jenis", "category name"},
        "description": {
            "description",
            "deskripsi",
            "keterangan",
            "catatan",
            "note",
            "notes",
        },
    }
    normalized = {str(column).strip().casefold(): column for column in columns}
    result = {}
    for field, names in aliases.items():
        result[field] = next(
            (normalized[name] for name in names if name in normalized), None
        )
    return result


def normalize_import_rows(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """Validate an imported CSV/XLSX table and normalize its column names."""
    if frame.empty:
        raise ValueError("File tidak berisi transaksi.")
    columns = _column_map(list(frame.columns))
    missing = [field for field in ("date", "amount") if columns[field] is None]
    if missing:
        raise ValueError(
            "Kolom wajib tidak ditemukan: tanggal dan nominal. "
            "Gunakan kolom date/tanggal dan amount/nominal."
        )

    transactions = []
    errors = []
    for row_number, (_, row) in enumerate(frame.iterrows(), start=2):
        try:
            parsed_date = pd.to_datetime(
                row[columns["date"]], errors="coerce", format="mixed", dayfirst=True
            )
            if pd.isna(parsed_date):
                raise ValueError("tanggal tidak valid")
            transaction_date = parsed_date.date().isoformat()
            amount = parse_amount(row[columns["amount"]])
            currency_value = row[columns["currency"]] if columns["currency"] else "IDR"
            currency = (
                "IDR"
                if pd.isna(currency_value) or not str(currency_value).strip()
                else str(currency_value).strip().upper()
            )
            if not re.fullmatch(r"[A-Z]{3}", currency):
                raise ValueError(f"kode mata uang tidak valid: {currency}")
            category_value = row[columns["category"]] if columns["category"] else "Lainnya"
            category = (
                "Lainnya"
                if pd.isna(category_value) or not str(category_value).strip()
                else str(category_value).strip()
            )
            description_value = (
                row[columns["description"]] if columns["description"] else ""
            )
            description = (
                ""
                if pd.isna(description_value)
                else str(description_value).strip()
            )
            transactions.append(
                {
                    "id": str(uuid.uuid4()),
                    "date": transaction_date,
                    "original_amount": amount,
                    "currency": currency,
                    "exchange_rate": 1.0,
                    "amount_idr": amount,
                    "category": category,
                    "description": description,
                }
            )
        except (ValueError, TypeError, OverflowError) as exc:
            errors.append(f"Baris {row_number}: {exc}")
    if errors:
        raise ValueError("Data impor tidak valid:\n" + "\n".join(errors[:10]))
    return transactions


def read_uploaded_file(uploaded_file: Any) -> pd.DataFrame:
    """Read an uploaded CSV or Excel file into a dataframe."""
    extension = uploaded_file.name.rsplit(".", 1)[-1].lower()
    content = io.BytesIO(uploaded_file.getvalue())
    if extension == "csv":
        try:
            return pd.read_csv(content)
        except (
            UnicodeDecodeError,
            pd.errors.EmptyDataError,
            pd.errors.ParserError,
        ) as exc:
            raise ValueError(f"File CSV tidak dapat dibaca: {exc}") from exc
    if extension == "xlsx":
        try:
            return pd.read_excel(content, engine="openpyxl")
        except (ValueError, OSError, ImportError) as exc:
            raise ValueError(f"File Excel tidak dapat dibaca: {exc}") from exc
    raise ValueError("Format file harus CSV atau XLSX.")


# --- Menyimpan pengeluaran pada akun aktif ---

def _add_transactions(transactions: list[dict[str, Any]], services: Any) -> None:
    user = st.session_state.user
    if not user:
        raise RuntimeError("Masuk terlebih dahulu untuk menyimpan transaksi.")
    services.save_user_records(int(user["id"]), transactions, "expense")
    st.session_state.transactions.extend(transactions)
    st.session_state.undo_stack.extend(item["id"] for item in transactions)
    st.session_state.ai_analysis = ""
    st.session_state.ai_chat = []
    services._sync_google_sheets_after_change()
