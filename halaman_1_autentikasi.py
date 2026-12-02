"""Halaman 1: Autentikasi - masuk dan daftar akun."""

from typing import Any

import hashlib
import hmac
import re
import secrets
import sqlite3

import pymysql

import streamlit as st


def render_page(services: Any) -> None:
    DATABASE_ERRORS = services.DATABASE_ERRORS

    st.subheader("Selamat datang di SmartSpend")
    st.caption(
        "Catat uang masuk dan keluar, lalu lihat ringkasannya dalam satu tempat."
    )
    guide_col1, guide_col2, guide_col3 = st.columns(3)
    guide_col1.markdown("**1. Catat**  \nMasukkan pemasukan dan pengeluaran.")
    guide_col2.markdown("**2. Pahami**  \nLihat saldo dan pola di Ringkasan.")
    guide_col3.markdown("**3. Rencanakan**  \nMinta saran atau unduh laporan.")
    st.info(
        "Data tersimpan di komputer yang menjalankan aplikasi. Buat akun "
        "SmartSpend di bawah; akun ini berbeda dari akun MySQL."
    )
    with st.expander("Tentang keamanan dan penyimpanan data"):
        st.write(
            "Kata sandi akun disimpan dalam bentuk hash. Catatan keuangan "
            "tersimpan di database lokal dan belum dienkripsi. Gunakan perangkat "
            "tepercaya dan jangan masukkan informasi yang sangat sensitif."
        )
    login_tab, register_tab = st.tabs(["Masuk", "Daftar akun"])
    with login_tab:
        with st.form("login_form"):
            username = st.text_input("Username", key="login_username")
            password = st.text_input(
                "Kata sandi", type="password", key="login_password"
            )
            submitted = st.form_submit_button(
                "Masuk", type="primary", use_container_width=True
            )
        if submitted:
            try:
                user = authenticate_user(username, password, services)
                if user is None:
                    st.error("Username atau kata sandi tidak sesuai.")
                else:
                    st.session_state.user = user
                    _load_active_user_records(user, services)
                    st.rerun()
            except DATABASE_ERRORS as exc:
                st.error(f"Gagal mengakses database akun: {exc}")

    with register_tab:
        with st.form("register_form"):
            new_username = st.text_input(
                "Username (3-30 karakter)", key="register_username"
            )
            new_password = st.text_input(
                "Kata sandi (minimal 8 karakter)",
                type="password",
                key="register_password",
            )
            confirm_password = st.text_input(
                "Ulangi kata sandi",
                type="password",
                key="register_password_confirm",
            )
            submitted = st.form_submit_button(
                "Buat akun", type="primary", use_container_width=True
            )
        if submitted:
            if new_password != confirm_password:
                st.error("Konfirmasi kata sandi tidak sama.")
            else:
                try:
                    user_id = register_user(new_username, new_password, services)
                    user = {"id": user_id, "username": new_username.strip()}
                    st.session_state.user = user
                    _load_active_user_records(user, services)
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
                except DATABASE_ERRORS as exc:
                    st.error(f"Gagal membuat akun: {exc}")


# --- Helper autentikasi: hash kata sandi dan akses akun ---

def _hash_password(password: str, salt: bytes, services: Any) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, services.PASSWORD_ITERATIONS
    )


def register_user(username: str, password: str, services: Any) -> int:
    """Create an account and return its ID; passwords are salted and hashed."""
    normalized_username = username.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", normalized_username):
        raise ValueError(
            "Username harus 3-30 karakter dan hanya boleh berisi huruf, "
            "angka, titik, garis bawah, atau tanda hubung."
        )
    if len(password) < 8:
        raise ValueError("Kata sandi harus terdiri dari minimal 8 karakter.")
    if len(password) > 1024:
        raise ValueError("Kata sandi terlalu panjang.")

    salt = secrets.token_bytes(services.PASSWORD_SALT_BYTES)
    password_hash = _hash_password(password, salt, services)
    try:
        with services._connect_database() as connection:
            cursor = connection.execute(
                "INSERT INTO users(username, password_salt, password_hash) "
                "VALUES (?, ?, ?)",
                (normalized_username, salt, password_hash),
            )
            return int(cursor.lastrowid)
    except services.APPLICATION_DATABASE_ERRORS as exc:
        duplicate_username = (
            isinstance(exc, sqlite3.IntegrityError)
            and "users.username" in str(exc)
        ) or (
            isinstance(exc, pymysql.IntegrityError)
            and bool(exc.args)
            and exc.args[0] == 1062
        )
        if duplicate_username:
            raise ValueError("Username tersebut sudah digunakan.") from exc
        raise


def authenticate_user(username: str, password: str, services: Any) -> dict[str, Any] | None:
    """Verify credentials without revealing whether a username exists."""
    if len(password) > 1024:
        return None
    normalized_username = username.strip()
    with services._connect_database() as connection:
        row = connection.execute(
            "SELECT id, username, password_salt, password_hash "
            "FROM users WHERE LOWER(username) = LOWER(?)",
            (normalized_username,),
        ).fetchone()
    if row is None:
        salt = b"\0" * services.PASSWORD_SALT_BYTES
        expected_hash = b"\0" * hashlib.sha256().digest_size
        actual_hash = _hash_password(password[:1024], salt, services)
        hmac.compare_digest(expected_hash, actual_hash)
        return None
    actual_hash = _hash_password(password[:1024], bytes(row["password_salt"]), services)
    if not hmac.compare_digest(bytes(row["password_hash"]), actual_hash):
        return None
    return {"id": int(row["id"]), "username": str(row["username"])}


# --- Memuat catatan setelah pengguna berhasil masuk ---

def _load_active_user_records(user: dict[str, Any], services: Any) -> None:
    user_id = int(user["id"])
    st.session_state.transactions = services.load_user_records(user_id, "expense")
    st.session_state.incomes = services.load_user_records(user_id, "income")
    st.session_state.undo_stack = [
        item["id"] for item in st.session_state.transactions
    ]
    st.session_state.income_undo_stack = [
        item["id"] for item in st.session_state.incomes
    ]
    st.session_state.ai_analysis = ""
    st.session_state.ai_chat = []
    st.session_state.last_exchange_rate = None
    for key in (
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
    services._sync_google_sheets_after_change()
