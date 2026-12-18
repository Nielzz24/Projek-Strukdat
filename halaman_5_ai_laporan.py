"""Halaman 5: AI dan Laporan - analisis, tanya-jawab, dan ekspor."""

import io
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import requests
import streamlit as st
from dotenv import dotenv_values
from streamlit.errors import StreamlitSecretNotFoundError
from fpdf import FPDF

from halaman_2_ringkasan import category_totals
from halaman_3_pengeluaran import sort_transactions
from merge_sort import merge_sort

TRANSACTION_FIELDS = [
    "id",
    "date",
    "original_amount",
    "currency",
    "exchange_rate",
    "amount_idr",
    "category",
    "description",
]

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-3.5-flash-lite:generateContent"
)

GEMINI_ENV_FILE = Path(__file__).resolve().parent / "tests" / ".env"


def get_gemini_api_key() -> str:
    """Prefer the local env file, then the process environment or app secrets."""
    file_key = dotenv_values(GEMINI_ENV_FILE).get("GEMINI_API_KEY")
    if isinstance(file_key, str) and file_key.strip():
        return file_key.strip()

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        return api_key
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except StreamlitSecretNotFoundError:
        return ""


def render_page(services: Any) -> None:
    st.header("AI Coach & laporan")
    st.caption(
        "Dapatkan gambaran pola keuangan dari catatan Anda dan unduh salinannya."
    )
    transactions = st.session_state.transactions
    incomes = st.session_state.incomes
    api_key = get_gemini_api_key()

    if api_key:
        st.info("Gemini API key terkonfigurasi; validitas diperiksa saat digunakan.")
    else:
        st.info(
            "Gemini belum dikonfigurasi. AI Coach menggunakan analisis lokal "
            "sampai pengelola menambahkan GEMINI_API_KEY ke secrets atau environment."
        )

    st.caption(
        "Saran AI bersifat informatif, bukan nasihat keuangan profesional. "
        "Jangan gunakan aplikasi untuk menyimpan data sensitif."
    )

    # Analisis merangkum pola catatan dan menampilkan saran penghematan.
    if st.button(
        "Analisis keuangan saya",
        type="primary",
        disabled=not transactions and not incomes,
        use_container_width=True,
    ):
        if api_key:
            prompt = (
                "Anda adalah AI Financial Coach yang membantu mahasiswa dan pekerja muda "
                "mengelola pengeluaran. Analisis data berikut dalam bahasa Indonesia. "
                "Tunjukkan kebocoran/pola boros dengan bukti angka, lalu berikan 3-5 "
                "saran penghematan konkret yang terukur (nominal atau frekuensi). "
                "Jangan mengarang pendapatan atau kondisi pengguna.\n\n"
                + transaction_summary(transactions, incomes)
            )
            with st.spinner("Gemini sedang menganalisis pengeluaran..."):
                try:
                    st.session_state.ai_analysis = ask_gemini(
                        prompt, api_key=api_key
                    )
                except RuntimeError as exc:
                    st.error(str(exc))
        else:
            st.session_state.ai_analysis = local_financial_analysis(
                transactions, incomes
            )

    if st.session_state.ai_analysis:
        st.subheader("Hasil analisis")
        st.markdown(st.session_state.ai_analysis)

    # Tanya-jawab memakai konteks catatan; riwayat percakapan ditampilkan di bawah.
    st.subheader("Tanya AI Financial Coach")
    with st.form("ai_chat_form", clear_on_submit=True):
        question = st.text_area(
            "Tanyakan simulasi anggaran atau cara menghemat",
            max_chars=1000,
            placeholder="Contoh: Berapa total pengeluaran Makanan saya minggu ini?",
        )
        submitted = st.form_submit_button(
            "Kirim pertanyaan", use_container_width=True
        )

    if submitted:
        clean_question = question.strip()
        if not clean_question:
            st.warning("Tulis pertanyaan terlebih dahulu.")
        else:
            conversation = st.session_state.ai_chat[-6:]
            context_data = transaction_summary(transactions, incomes)
            if api_key:
                with st.spinner("Menunggu jawaban Gemini..."):
                    try:
                        answer = ask_gemini(
                            clean_question,
                            api_key=api_key,
                            history=conversation,
                            financial_context=context_data,
                        )
                    except RuntimeError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state.ai_chat.extend(
                            [("user", clean_question), ("assistant", answer)]
                        )
                        st.rerun()
            else:
                answer = answer_local_question(
                    clean_question, transactions, incomes
                )
                st.session_state.ai_chat.extend(
                    [("user", clean_question), ("assistant", answer)]
                )
                st.rerun()

    for role, message in st.session_state.ai_chat:
        with st.chat_message("user" if role == "user" else "assistant"):
            st.markdown(message)

    # Laporan dapat diunduh sebagai Excel atau PDF.
    st.subheader("Ekspor laporan")
    st.caption(
        "Laporan mencakup riwayat transaksi, rekap per kategori, dan hasil analisis AI."
    )
    excel_col, pdf_col = st.columns(2)
    excel_col.download_button(
        "Unduh laporan Excel",
        data=_make_excel_report(
            transactions, st.session_state.ai_analysis, incomes
        ),
        file_name="smartspend_laporan.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        use_container_width=True,
    )
    pdf_col.download_button(
        "Unduh laporan PDF",
        data=_make_pdf_report(
            transactions, st.session_state.ai_analysis, incomes
        ),
        file_name="smartspend_laporan.pdf",
        mime="application/pdf",
        use_container_width=True,
    )


# --- Helper AI Coach: ringkasan dan Gemini ---

def transaction_summary(
    transactions: list[dict[str, Any]], incomes: list[dict[str, Any]] | None = None
) -> str:
    """Build the compact, de-identified financial context sent to Gemini."""
    incomes = incomes or []
    if not transactions and not incomes:
        return "Belum ada transaksi untuk dianalisis."
    totals = category_totals(transactions)
    daily_totals: dict[str, float] = {}
    for transaction in transactions:
        transaction_date = str(transaction["date"])
        daily_totals[transaction_date] = daily_totals.get(transaction_date, 0.0) + float(
            transaction["amount_idr"]
        )
    all_categories = merge_sort(
        totals.items(), key=lambda item: item[1], reverse=True
    )
    top_transactions = sort_transactions(transactions)[:3]
    category_lines = "\n".join(
        f"- {name}: Rp{amount:,.0f}" for name, amount in all_categories
    )
    daily_lines = "\n".join(
        f"- {day}: Rp{amount:,.0f}"
        for day, amount in merge_sort(daily_totals.items())[-14:]
    )
    transaction_lines = "\n".join(
        f"- {item['date']} | {item['category']} | Rp{float(item['amount_idr']):,.0f}"
        for item in top_transactions
    )
    income_total = sum(float(item["amount_idr"]) for item in incomes)
    expense_total = sum(daily_totals.values())
    period = (
        f"{min(daily_totals)} sampai {max(daily_totals)}"
        if daily_totals
        else f"{min(item['date'] for item in incomes)} sampai "
        f"{max(item['date'] for item in incomes)}"
    )
    expense_context = (
        f"Jumlah pengeluaran: {len(transactions)}\n"
        f"Total pengeluaran: Rp{expense_total:,.0f}\n"
        f"Total per kategori:\n{category_lines or '(belum ada)'}\n"
        f"Pengeluaran harian (maksimal 14 hari):\n{daily_lines or '(belum ada)'}\n"
        f"Transaksi terbesar:\n{transaction_lines or '(belum ada)'}\n"
    )
    return (
        f"Periode data: {period}\n"
        f"Total pemasukan: Rp{income_total:,.0f} ({len(incomes)} catatan)\n"
        f"Total pengeluaran: Rp{expense_total:,.0f} ({len(transactions)} catatan)\n"
        f"Sisa arus kas tercatat: Rp{income_total - expense_total:,.0f}\n"
        f"{expense_context}"
    )


def ask_gemini(
    prompt: str,
    api_key: str | None = None,
    history: list[tuple[str, str]] | None = None,
    financial_context: str | None = None,
) -> str:
    """Send a prompt and optional chat history to Gemini Flash-Lite."""
    api_key = (api_key or get_gemini_api_key()).strip()
    if not api_key or api_key == "MASUKKAN_API_KEY_GEMINI_ANDA_DI_SINI":
        raise RuntimeError("Gemini API key belum diisi.")

    system_text = (
        "Anda adalah asisten SmartSpend yang menjawab dalam bahasa Indonesia. "
        "Fokus utama Anda adalah menjawab pertanyaan terbaru pengguna secara "
        "langsung, akurat, dan relevan. Gunakan riwayat percakapan hanya jika "
        "pertanyaan merujuk ke obrolan sebelumnya. Jangan mengarang fakta atau "
        "angka; jika data yang ditanyakan tidak ada di catatan, jelaskan dengan "
        "jujur. Untuk pertanyaan umum di luar keuangan, jawab sesuai topiknya "
        "tanpa memaksakan kaitan dengan keuangan. Tandai asumsi dengan jelas "
        "untuk simulasi atau perkiraan."
    )
    if financial_context:
        system_text += (
            "\n\nReferensi data keuangan pengguna (gunakan HANYA jika relevan "
            "dengan pertanyaan pengguna):\n"
            f"{financial_context}"
        )

    contents = [
        {
            "role": "model" if role == "assistant" else "user",
            "parts": [{"text": message}],
        }
        for role, message in (history or [])
        if role in ("user", "assistant")
    ]
    contents.append({"role": "user", "parts": [{"text": prompt}]})

    try:
        response = requests.post(
            GEMINI_URL,
            headers={"x-goog-api-key": api_key},
            json={
                "systemInstruction": {"parts": [{"text": system_text}]},
                "contents": contents,
                "generationConfig": {
                    "maxOutputTokens": 1024,
                    "thinkingConfig": {"thinkingLevel": "minimal"},
                },
            },
            timeout=(10, 30),
        )
        payload = response.json()
        if not response.ok:
            if response.status_code == 401:
                raise RuntimeError(
                    "Google menolak Gemini API key (401). Buat API key baru "
                    "di Google AI Studio, ganti nilai GEMINI_API_KEY di "
                    "tests/.env, lalu mulai ulang aplikasi."
                )
            if response.status_code == 403:
                raise RuntimeError(
                    "Akses Gemini ditolak (403). Periksa pembatasan API key "
                    "dan pastikan Generative Language API aktif di project Google."
                )
            error_msg = payload.get("error", {}).get("message", response.text)
            raise RuntimeError(
                f"Gemini API error ({response.status_code}): {error_msg}"
            )
    except requests.Timeout as exc:
        raise RuntimeError(
            "Gemini terlalu lama merespons. Coba lagi beberapa saat; "
            "jika berulang, periksa koneksi internet atau proxy."
        ) from exc
    except requests.RequestException as exc:
        raise RuntimeError(f"Permintaan ke Gemini gagal: {exc}") from exc
    except ValueError as exc:
        raise RuntimeError("Gemini mengirim respons yang tidak valid.") from exc

    candidates = payload.get("candidates", [])
    if not candidates:
        feedback = payload.get("promptFeedback", {})
        reason = feedback.get("blockReason", "tidak ada jawaban dari model")
        raise RuntimeError(f"Gemini tidak menghasilkan jawaban: {reason}.")
    parts = candidates[0].get("content", {}).get("parts", [])
    answer = "\n".join(
        part["text"] for part in parts if isinstance(part.get("text"), str)
    ).strip()
    if not answer:
        raise RuntimeError("Respons Gemini tidak berisi teks jawaban.")
    return answer


# --- Helper laporan: pembuatan berkas Excel dan PDF ---

def _make_excel_report(
    transactions: list[dict[str, Any]],
    ai_analysis: str,
    incomes: list[dict[str, Any]] | None = None,
) -> bytes:
    incomes = incomes or []
    rows = pd.DataFrame(transactions, columns=TRANSACTION_FIELDS)
    if not rows.empty:
        rows = rows.rename(
            columns={
                "date": "Tanggal",
                "original_amount": "Nominal Asli",
                "currency": "Mata Uang",
                "exchange_rate": "Kurs ke IDR",
                "amount_idr": "Nominal (IDR)",
                "category": "Kategori",
                "description": "Deskripsi",
            }
        ).drop(columns=["id"])
    totals = category_totals(transactions)
    category_frame = pd.DataFrame(
        [
            {"Kategori": category, "Total (IDR)": amount}
            for category, amount in merge_sort(
                totals.items(), key=lambda item: item[1], reverse=True
            )
        ],
        columns=["Kategori", "Total (IDR)"],
    )
    analysis_frame = pd.DataFrame(
        [{"Hasil Analisis AI": ai_analysis or "Belum ada analisis AI."}]
    )
    income_frame = pd.DataFrame(incomes, columns=TRANSACTION_FIELDS)
    if not income_frame.empty:
        income_frame = income_frame.rename(
            columns={
                "date": "Tanggal",
                "original_amount": "Nominal Asli",
                "currency": "Mata Uang",
                "exchange_rate": "Kurs ke IDR",
                "amount_idr": "Nominal (IDR)",
                "category": "Sumber",
                "description": "Deskripsi",
            }
        ).drop(columns=["id"])
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        rows.to_excel(writer, sheet_name="Transaksi", index=False)
        income_frame.to_excel(writer, sheet_name="Pemasukan", index=False)
        category_frame.to_excel(writer, sheet_name="Rekap Kategori", index=False)
        analysis_frame.to_excel(writer, sheet_name="Analisis AI", index=False)
    return output.getvalue()


def _make_pdf_report(
    transactions: list[dict[str, Any]],
    ai_analysis: str,
    incomes: list[dict[str, Any]] | None = None,
) -> bytes:
    incomes = incomes or []
    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "SmartSpend AI - Laporan Keuangan", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.cell(
        0,
        7,
        f"Dibuat: {datetime.now().strftime('%d-%m-%Y %H:%M')}",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    def write_text(text: str) -> None:
        safe_text = text.encode("latin-1", errors="replace").decode("latin-1")
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 6, safe_text)

    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Rekap kategori", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    totals = category_totals(transactions)
    if totals:
        for category, amount in merge_sort(
            totals.items(), key=lambda item: item[1], reverse=True
        ):
            write_text(f"{category}: Rp{amount:,.0f}")
    else:
        write_text("Belum ada transaksi.")

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Riwayat transaksi", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=9)
    for transaction in sort_transactions(transactions, "date_desc"):
        write_text(
            f"{transaction['date']} | {transaction['category']} | "
            f"{transaction['currency']} {float(transaction['original_amount']):,.2f} "
            f"(Rp{float(transaction['amount_idr']):,.0f})"
        )
        if transaction["description"]:
            write_text(str(transaction["description"]))
        pdf.ln(1)

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Riwayat pemasukan", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=9)
    if incomes:
        for income in merge_sort(incomes, key=lambda item: item["date"], reverse=True):
            write_text(
                f"{income['date']} | {income['category']} | "
                f"{income['currency']} {float(income['original_amount']):,.2f} "
                f"(Rp{float(income['amount_idr']):,.0f})"
            )
            if income["description"]:
                write_text(str(income["description"]))
            pdf.ln(1)
    else:
        write_text("Belum ada pemasukan.")

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Analisis dan saran AI", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    write_text(ai_analysis or "Belum ada analisis AI.")
    return bytes(pdf.output())

def local_financial_analysis(
    transactions: list[dict[str, Any]],
    incomes: list[dict[str, Any]] | None = None,
) -> str:
    """Create grounded, rule-based spending insights without an external AI key."""
    incomes = incomes or []
    income_total = sum(float(item["amount_idr"]) for item in incomes)
    if not transactions:
        if incomes:
            return (
                f"Total pemasukan tercatat **Rp{income_total:,.0f}** dalam "
                f"{len(incomes)} catatan. Belum ada pengeluaran yang tercatat, "
                "jadi sisa arus kas berdasarkan data yang ada sama dengan total "
                "pemasukan. Catat pengeluaran agar saya dapat menganalisis "
                "kebiasaan belanja dan saran penghematan."
            )
        return "Belum ada catatan. Tambahkan pemasukan atau pengeluaran untuk mendapatkan analisis."
    totals = category_totals(transactions)
    total_spending = sum(totals.values())
    top_categories = merge_sort(
        totals.items(), key=lambda item: item[1], reverse=True
    )
    transaction_count = len(transactions)
    top_category, top_amount = top_categories[0]
    top_share = top_amount / total_spending * 100 if total_spending else 0
    largest = sort_transactions(transactions)[0]
    start_date = min(str(item["date"]) for item in transactions)
    end_date = max(str(item["date"]) for item in transactions)
    suggested_reduction = top_amount * 0.1

    lines = [
        "**Ringkasan pengeluaran**",
        f"- Total tercatat: **Rp{total_spending:,.0f}** dalam {transaction_count} transaksi.",
        f"- Pemasukan tercatat: **Rp{income_total:,.0f}** dalam {len(incomes)} catatan.",
        f"- Sisa arus kas tercatat: **Rp{income_total - total_spending:,.0f}** "
        "(pemasukan dikurangi pengeluaran yang tercatat).",
        f"- Periode data: {start_date} sampai {end_date}.",
        f"- Kategori terbesar: **{top_category}**, Rp{top_amount:,.0f} "
        f"({top_share:.1f}% dari total).",
        f"- Transaksi terbesar: Rp{float(largest['amount_idr']):,.0f} "
        f"untuk {largest['category']} pada {largest['date']}.",
        "",
        "**Saran yang bisa dicoba**",
        f"- Coba kurangi pengeluaran kategori {top_category} sebesar 10% pada "
        f"periode berikutnya. Jika pola belanja sama, target penghematannya sekitar "
        f"**Rp{suggested_reduction:,.0f}**.",
    ]
    if transaction_count > 1:
        average = total_spending / transaction_count
        lines.append(
            f"- Rata-rata transaksi tercatat adalah **Rp{average:,.0f}**. "
            "Tinjau kembali transaksi non-esensial sebelum mengulang pembelian."
        )
    if len(top_categories) > 1:
        second_category, second_amount = top_categories[1]
        lines.append(
            f"- Kategori terbesar berikutnya adalah {second_category} "
            f"(Rp{second_amount:,.0f}); bandingkan kebutuhan kategori ini saat "
            "menyusun batas belanja."
        )
    lines.extend(
        [
            "",
            "_Analisis lokal berbasis pola transaksi; bukan model generatif atau "
            "nasihat keuangan profesional. Nilai sisa arus kas hanya menggunakan "
            "catatan pemasukan dan pengeluaran yang tersedia._",
        ]
    )
    return "\n".join(lines)


def answer_local_question(
    question: str,
    transactions: list[dict[str, Any]],
    incomes: list[dict[str, Any]] | None = None,
) -> str:
    """Answer common spending questions using only the user's local transactions."""
    incomes = incomes or []
    if not transactions and not incomes:
        return (
            "Belum ada catatan untuk dijadikan dasar jawaban. Tambahkan pemasukan "
            "atau pengeluaran terlebih dahulu."
        )
    normalized_question = question.casefold()
    totals = category_totals(transactions)
    total_spending = sum(totals.values())
    total_income = sum(float(item["amount_idr"]) for item in incomes)
    ordered_categories = merge_sort(
        totals.items(), key=lambda item: item[1], reverse=True
    )
    if any(word in normalized_question for word in ("saldo", "sisa", "arus kas")):
        return (
            f"Sisa arus kas dari catatan saat ini **Rp{total_income - total_spending:,.0f}** "
            f"(pemasukan Rp{total_income:,.0f} dikurangi pengeluaran "
            f"Rp{total_spending:,.0f}). Ini hanya berdasarkan data yang sudah dicatat."
        )
    if any(word in normalized_question for word in ("pemasukan", "pendapatan", "gaji")):
        return (
            f"Total pemasukan yang tercatat adalah **Rp{total_income:,.0f}** "
            f"dari {len(incomes)} catatan."
            if incomes
            else "Belum ada pemasukan yang tercatat."
        )
    requested_category = next(
        (
            category
            for category in merge_sort(totals, key=len, reverse=True)
            if category.casefold() in normalized_question
        ),
        None,
    )
    if requested_category:
        category_amount = totals[requested_category]
        category_count = sum(
            1 for item in transactions if item["category"] == requested_category
        )
        return (
            f"Pengeluaran kategori **{requested_category}** tercatat "
            f"**Rp{category_amount:,.0f}** dalam {category_count} transaksi "
            f"({category_amount / total_spending * 100:.1f}% dari total). "
            f"Target pengurangan 10% untuk periode berikutnya sekitar "
            f"**Rp{category_amount * 0.1:,.0f}**."
        )
    if any(word in normalized_question for word in ("hemat", "saran", "bocor", "boros")):
        return local_financial_analysis(transactions, incomes)
    if any(
        word in normalized_question
        for word in ("total", "berapa", "jumlah", "pengeluaran", "keluar")
    ):
        if not ordered_categories:
            return (
                f"Belum ada pengeluaran tercatat. Pemasukan yang tercatat "
                f"Rp{total_income:,.0f}."
            )
        top_category, top_amount = ordered_categories[0]
        return (
            f"Total pengeluaran yang tercatat adalah **Rp{total_spending:,.0f}** "
            f"dari {len(transactions)} transaksi. Kategori terbesar adalah "
            f"**{top_category}** (Rp{top_amount:,.0f}). "
            f"Periode data: {min(item['date'] for item in transactions)} sampai "
            f"{max(item['date'] for item in transactions)}."
        )
    top_category_summary = (
        f"Kategori terbesar {ordered_categories[0][0]} "
        f"(Rp{ordered_categories[0][1]:,.0f})."
        if ordered_categories
        else "Belum ada kategori pengeluaran."
    )
    return (
        "Saya bisa membantu merangkum total pengeluaran, melihat kategori tertentu, "
        "pemasukan, sisa arus kas, atau memberi saran penghematan dari catatan. "
        f"Pemasukan Rp{total_income:,.0f}, pengeluaran Rp{total_spending:,.0f}. "
        f"{top_category_summary} "
        "Coba tanyakan, misalnya: “Berapa pengeluaran Makanan?” atau "
        "“Bagaimana cara menghemat?”."
    )