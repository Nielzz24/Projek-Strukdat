"""Halaman 4: Pemasukan - pencatatan sumber pemasukan dan riwayat."""

import uuid
from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from halaman_3_pengeluaran import undo_last_transaction


def render_page(services: Any) -> None:
    CURRENCIES = services.CURRENCIES
    DATABASE_ERRORS = services.DATABASE_ERRORS
    _sync_google_sheets_after_change = services._sync_google_sheets_after_change
    convert_to_idr = services.convert_to_idr
    delete_user_record = services.delete_user_record

    st.header("Pemasukan")
    st.caption(
        "Catat gaji, beasiswa, freelance, atau sumber lain. Pemasukan akan "
        "digabungkan ke Ringkasan, tetapi tetap terpisah dari pengeluaran."
    )
    # Form pemasukan memakai konversi mata uang yang sama dengan pengeluaran.
    with st.form("income_form", clear_on_submit=True):
        date_col, amount_col = st.columns(2)
        income_date = date_col.date_input(
            "Tanggal pemasukan", value=date.today(), key="income_date"
        )
        amount = amount_col.number_input(
            "Nominal pemasukan",
            min_value=0.01,
            value=100000.0,
            step=10000.0,
            key="income_amount",
        )
        currency_col, source_col = st.columns(2)
        currency = currency_col.selectbox(
            "Mata uang pemasukan", CURRENCIES, key="income_currency"
        )
        source = source_col.selectbox(
            "Sumber pemasukan",
            [
                "Gaji",
                "Beasiswa",
                "Freelance",
                "Usaha",
                "Investasi",
                "Hadiah",
                "Lainnya",
            ],
            key="income_source",
        )
        description = st.text_input(
            "Deskripsi pemasukan", max_chars=200, key="income_description"
        )
        submitted = st.form_submit_button(
            "Simpan pemasukan", type="primary", use_container_width=True
        )
    if submitted:
        try:
            amount_idr, exchange_rate = convert_to_idr(amount, currency)
            income = {
                "id": str(uuid.uuid4()),
                "date": income_date.isoformat(),
                "original_amount": float(amount),
                "currency": currency,
                "exchange_rate": exchange_rate,
                "amount_idr": amount_idr,
                "category": source,
                "description": description.strip(),
            }
            _add_incomes([income], services)
            st.success(
                f"Pemasukan tersimpan: Rp{amount_idr:,.0f} "
                f"(kurs {currency}/IDR: {exchange_rate:,.4f})."
            )
        except RuntimeError as exc:
            st.error(str(exc))
        except DATABASE_ERRORS as exc:
            st.error(f"Gagal menyimpan pemasukan: {exc}")

    # Tampilkan total, sediakan undo untuk catatan terakhir, dan riwayat pemasukan.
    incomes = st.session_state.incomes
    undo_col, total_col = st.columns(2)
    with undo_col:
        if st.button(
            "Undo pemasukan terakhir",
            disabled=not st.session_state.income_undo_stack,
            use_container_width=True,
        ):
            record_id = st.session_state.income_undo_stack[-1]
            try:
                deleted = delete_user_record(
                    int(st.session_state.user["id"]), record_id, "income"
                )
                if not deleted:
                    st.error("Pemasukan tidak ditemukan di akun ini.")
                else:
                    removed = undo_last_transaction(
                        st.session_state.incomes,
                        st.session_state.income_undo_stack,
                    )
                    if removed:
                        st.session_state.ai_analysis = ""
                        st.session_state.ai_chat = []
                        _sync_google_sheets_after_change()
                        st.success("Pemasukan terakhir berhasil dibatalkan.")
                        st.rerun()
            except DATABASE_ERRORS as exc:
                st.error(f"Gagal membatalkan pemasukan: {exc}")
    with total_col:
        st.metric(
            "Total pemasukan tercatat",
            f"Rp{sum(float(item['amount_idr']) for item in incomes):,.0f}",
        )
    st.subheader("Riwayat pemasukan")
    if incomes:
        table = pd.DataFrame(incomes).rename(
            columns={
                "date": "Tanggal",
                "original_amount": "Nominal asli",
                "currency": "Mata uang",
                "exchange_rate": "Kurs ke IDR",
                "amount_idr": "Nominal (IDR)",
                "category": "Sumber",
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
        st.info("Belum ada pemasukan. Gunakan formulir di atas untuk mencatatnya.")


# --- Menyimpan pemasukan pada akun aktif ---

def _add_incomes(incomes: list[dict[str, Any]], services: Any) -> None:
    user = st.session_state.user
    if not user:
        raise RuntimeError("Masuk terlebih dahulu untuk menyimpan pemasukan.")
    services.save_user_records(int(user["id"]), incomes, "income")
    st.session_state.incomes.extend(incomes)
    st.session_state.income_undo_stack.extend(item["id"] for item in incomes)
    st.session_state.ai_analysis = ""
    st.session_state.ai_chat = []
    services._sync_google_sheets_after_change()
