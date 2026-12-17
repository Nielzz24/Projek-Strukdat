"""Halaman 2: Ringkasan - metrik dan visualisasi keuangan."""

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from merge_sort import merge_sort


def render_page(services: Any) -> None:
    st.header("Ringkasan keuangan")
    transactions = st.session_state.transactions
    incomes = st.session_state.incomes
    if not transactions and not incomes:
        st.info(
            "Belum ada catatan. Mulai dari **Pengeluaran** atau **Pemasukan** "
            "di navigasi sebelah kiri; ringkasan akan terisi otomatis."
        )
    else:
        st.caption(
            "Angka di bawah adalah akumulasi semua catatan pada akun ini, "
            "bukan saldo rekening bank."
        )
    totals = category_totals(transactions)
    total_spending = sum(totals.values())
    total_income = sum(float(item["amount_idr"]) for item in incomes)
    balance = total_income - total_spending
    # Metrik membandingkan pemasukan, pengeluaran, sisa tercatat, dan kategori terbesar.
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Total pemasukan", f"Rp{total_income:,.0f}")
    col2.metric("Total pengeluaran", f"Rp{total_spending:,.0f}")
    col3.metric("Sisa pemasukan tercatat", f"Rp{balance:,.0f}")
    leader = max(totals, key=totals.get) if totals else "Belum ada"
    leader_amount = totals.get(leader, 0.0)
    col4.metric(
        "Kategori terboros",
        leader,
        f"Rp{leader_amount:,.0f}" if leader != "Belum ada" else None,
    )
    st.caption(
        f"{len(incomes)} pemasukan dan {len(transactions)} pengeluaran tersimpan."
    )

    # Visualisasi membantu menjelaskan distribusi kategori dan tren harian.
    chart_col1, chart_col2 = st.columns(2)
    with chart_col1:
        st.subheader("Alokasi pengeluaran")
        if totals:
            category_frame = pd.DataFrame(
                [
                    {"Kategori": category, "Pengeluaran (IDR)": amount}
                    for category, amount in totals.items()
                ]
            )
            st.plotly_chart(
                px.pie(
                    category_frame,
                    names="Kategori",
                    values="Pengeluaran (IDR)",
                    hole=0.55,
                    color_discrete_sequence=px.colors.qualitative.Set2,
                ),
                use_container_width=True,
            )
        else:
            st.info("Catat pengeluaran untuk melihat alokasi kategori.")
    with chart_col2:
        st.subheader("Arus kas harian")
        daily_totals: dict[tuple[str, str], float] = {}
        for kind, records in (("Pemasukan", incomes), ("Pengeluaran", transactions)):
            for record in records:
                key = (str(record["date"]), kind)
                daily_totals[key] = daily_totals.get(key, 0.0) + float(
                    record["amount_idr"]
                )
        if daily_totals:
            daily_frame = pd.DataFrame(
                [
                    {"Tanggal": day, "Jenis": kind, "Nominal (IDR)": amount}
                    for (day, kind), amount in merge_sort(daily_totals.items())
                ]
            )
            st.plotly_chart(
                px.line(
                    daily_frame,
                    x="Tanggal",
                    y="Nominal (IDR)",
                    color="Jenis",
                    markers=True,
                ),
                use_container_width=True,
            )
        else:
            st.info("Catat pemasukan atau pengeluaran untuk melihat arus kas.")

    if totals:
        st.subheader("Top 3 kategori pengeluaran")
        top_categories = merge_sort(
            totals.items(), key=lambda item: item[1], reverse=True
        )[:3]
        for index, (category, amount) in enumerate(top_categories, start=1):
            st.write(f"{index}. **{category}** — Rp{amount:,.0f}")


# --- Helper Ringkasan: agregasi total pengeluaran per kategori ---

def category_totals(transactions: list[dict[str, Any]]) -> dict[str, float]:
    """Aggregate spending by category using a dictionary (hash table)."""
    totals: dict[str, float] = {}
    for transaction in transactions:
        category = str(transaction["category"])
        totals[category] = totals.get(category, 0.0) + float(
            transaction["amount_idr"]
        )
    return totals
