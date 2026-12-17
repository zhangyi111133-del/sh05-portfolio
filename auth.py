# -*- coding: utf-8 -*-
"""
auth.py — accounts for the English build (register / sign in / sign out)

Only active when a database backend is configured (Neon).
- local file mode: no sign-in, single-user development and existing tests stay untouched
- cloud mode: sign-in required, every account's data is isolated by user_id in app_files

Passwords are never stored in clear text: PBKDF2-HMAC-SHA256, 260k iterations,
16-byte per-account salt, stored as "pbkdf2_sha256$iters$salt$digest" (base64) and
compared with hmac.compare_digest.

The session lives in Streamlit's session_state only: closing the tab signs you out.
For a demo build that is enough, and it keeps the attack surface small.
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import time
import uuid

import streamlit as st

import mailer
import storage
import storage_backend

PBKDF2_ITERATIONS = 260_000
SESSION_KEY = "auth_user"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
MIN_PASSWORD = 8
MAX_FAILS = 5
LOCK_SECONDS = 60

# Emailed codes: sign-up verification and password reset share one parameter set
# and are told apart by kind. Both need a configured mail service.
EMAIL_CODE_TTL_MINUTES = 10
EMAIL_CODE_MAX_ATTEMPTS = 5
EMAIL_CODE_RESEND_SECONDS = 60


# ===================== passwords =====================
def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return "pbkdf2_sha256$%d$%s$%s" % (
        PBKDF2_ITERATIONS,
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(dk).decode("ascii"),
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iters, salt_b64, hash_b64 = str(stored).split("$")
        if algo != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expect = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac.compare_digest(dk, expect)
    except Exception:
        return False


# ===================== state =====================
def auth_required() -> bool:
    """Sign-in is needed only with a database backend; local mode always passes.

    With a database it also confirms the database answers (result cached for 60 s).
    An unreachable database raises so require_login can show a retry card instead
    of a raw traceback page.
    """
    backend = storage_backend.get_backend()
    if not backend.supports_users:
        return False
    storage_backend.healthcheck()
    return True


def current_user():
    return st.session_state.get(SESSION_KEY)


def logout() -> None:
    st.session_state.pop(SESSION_KEY, None)
    # drop data bound to the previous account so it cannot leak into the next one
    for key in ("portfolio", "active_profile", "edit_epoch", "nav_epoch",
                "_startup_maintenance", "cache_report", "_login_fails",
                "_signup_stage", "_signup_email", "_signup_name",
                "_reset_stage", "_reset_email"):
        st.session_state.pop(key, None)


def _set_user(row) -> dict:
    user = {"id": row[0], "email": row[1], "name": row[2]}
    st.session_state[SESSION_KEY] = user
    return user


def _find_by_email(email: str):
    return storage_backend.get_backend().fetchone(
        "SELECT id, email, name, pw_hash FROM app_users WHERE email = ?",
        (email,))


def register(email: str, password: str, name: str = ""):
    """Create an account. Returns (ok, message, user)."""
    email = (email or "").strip().lower()
    name = (name or "").strip() or email.split("@")[0]
    if not EMAIL_RE.match(email):
        return False, "That email address does not look valid.", None
    if len(password or "") < MIN_PASSWORD:
        return False, "Password must be at least %d characters." % MIN_PASSWORD, None
    backend = storage_backend.get_backend()
    if _find_by_email(email):
        return False, "This email is already registered — please sign in (a forgotten password can be reset with an emailed code).", None
    uid = uuid.uuid4().hex
    try:
        backend.execute(
            "INSERT INTO app_users (id, email, name, pw_hash, created_at, last_login) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (uid, email, name[:40], hash_password(password),
             time.strftime("%Y-%m-%d %H:%M:%S"), ""))
    except Exception:
        return False, "Registration failed — the email may already be taken.", None
    return True, "Account created", {"id": uid, "email": email, "name": name[:40]}


def authenticate(email: str, password: str):
    """Check credentials. The error message does not reveal which field was wrong."""
    email = (email or "").strip().lower()
    if not email or not password:
        return False, "Enter both email and password.", None
    row = _find_by_email(email)
    if not row or not verify_password(password, row[3]):
        return False, "Email or password is incorrect.", None
    try:
        storage_backend.get_backend().execute(
            "UPDATE app_users SET last_login = ? WHERE id = ?",
            (time.strftime("%Y-%m-%d %H:%M:%S"), row[0]))
    except Exception:
        pass
    return True, "Signed in", {"id": row[0], "email": row[1], "name": row[2]}


# ===================== password reset (emailed code) =====================
# Shares app_reset_codes with sign-up verification, told apart by kind:
# 'signup' guards registration, 'reset' resets a forgotten password.
# Only the hash is stored, and a code is consumed the moment it is accepted.
def _reset_row(email: str):
    return storage_backend.get_backend().fetchone(
        "SELECT code_hash, created_at, expires_at, attempts, consumed_at "
        "FROM app_reset_codes WHERE email = ? AND kind = 'reset'", (email,))


def send_reset_code(email: str):
    """Send a 6-digit code to a registered address; returns (ok, message)."""
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        return False, "That email address does not look valid."
    if not _find_by_email(email):
        return False, "That email is not registered yet — please create an account first."
    if not mailer.configured():
        return False, "Mail service is not configured, so no code can be sent yet."
    row = _reset_row(email)
    if row and not row[4]:
        try:
            sent_at = time.mktime(time.strptime(str(row[1]), "%Y-%m-%d %H:%M:%S"))
        except Exception:
            sent_at = 0
        left = int(EMAIL_CODE_RESEND_SECONDS - (time.time() - sent_at))
        if left > 0:
            return False, "Too soon — please wait %d seconds." % left
    code = generate_email_code()
    now = time.time()
    storage_backend.get_backend().execute(
        "INSERT INTO app_reset_codes "
        "(email, code_hash, kind, created_at, expires_at, attempts, consumed_at) "
        "VALUES (?, ?, 'reset', ?, ?, 0, '') "
        "ON CONFLICT (email, kind) DO UPDATE SET code_hash = excluded.code_hash, "
        "created_at = excluded.created_at, expires_at = excluded.expires_at, "
        "attempts = 0, consumed_at = ''",
        (email, hash_password(code),
         time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
         time.strftime("%Y-%m-%d %H:%M:%S",
                       time.localtime(now + EMAIL_CODE_TTL_MINUTES * 60))))
    ok, msg = mailer.send_code(email, code, EMAIL_CODE_TTL_MINUTES, purpose="reset")
    if not ok:
        # Drop the row so a failed send does not leave the user stuck on cooldown
        try:
            storage_backend.get_backend().execute(
                "DELETE FROM app_reset_codes WHERE email = ? AND kind = 'reset'", (email,))
        except Exception:
            pass
        return False, msg
    return True, "Code sent to %s" % email


def verify_reset_code(email: str, code: str):
    """Check a reset code and consume it; returns (ok, message)."""
    email = (email or "").strip().lower()
    row = _reset_row(email)
    if not row:
        return False, "Request a code first."
    code_hash, _created, expires_at, attempts, consumed = row
    if consumed:
        return False, "That code was already used — request a new one."
    if expires_at and str(expires_at) < time.strftime("%Y-%m-%d %H:%M:%S"):
        return False, "That code has expired — request a new one."
    if int(attempts or 0) >= EMAIL_CODE_MAX_ATTEMPTS:
        return False, "Too many wrong attempts — request a new code."
    if not verify_password(str(code or "").strip(), code_hash):
        storage_backend.get_backend().execute(
            "UPDATE app_reset_codes SET attempts = attempts + 1 "
            "WHERE email = ? AND kind = 'reset'", (email,))
        return False, "Incorrect code."
    storage_backend.get_backend().execute(
        "UPDATE app_reset_codes SET consumed_at = ? WHERE email = ? AND kind = 'reset'",
        (time.strftime("%Y-%m-%d %H:%M:%S"), email))
    return True, "Verified"


def reset_password_with_code(email: str, code: str, new_password: str):
    """Code plus new password; returns (ok, message)."""
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        return False, "That email address does not look valid."
    if len(new_password or "") < MIN_PASSWORD:
        return False, "Password must be at least %d characters." % MIN_PASSWORD
    if not _find_by_email(email):
        return False, "That email is not registered yet — please create an account first."
    ok, msg = verify_reset_code(email, code)
    if not ok:
        return False, msg
    storage_backend.get_backend().execute(
        "UPDATE app_users SET pw_hash = ? WHERE email = ?",
        (hash_password(new_password), email))
    return True, "Password reset — please sign in with the new password"


def change_password(email: str, old_password: str, new_password: str):
    """Change the password while signed in: the current password is checked first."""
    email = (email or "").strip().lower()
    row = _find_by_email(email)
    if not row or not verify_password(old_password, row[3]):
        return False, "Current password is incorrect."
    if len(new_password or "") < MIN_PASSWORD:
        return False, "New password must be at least %d characters." % MIN_PASSWORD
    if old_password == new_password:
        return False, "The new password must differ from the current one."
    storage_backend.get_backend().execute(
        "UPDATE app_users SET pw_hash = ? WHERE email = ?",
        (hash_password(new_password), email))
    return True, "Password updated"


# ===================== sign-up email verification =====================
# Shares app_reset_codes with the password-reset code, distinguished by kind:
# 'signup' guards registration, 'reset' resets a forgotten password.
# Only the hash is stored, and app_users is written only after verification.
def generate_email_code() -> str:
    return "%06d" % secrets.randbelow(10 ** 6)


def _signup_row(email: str):
    return storage_backend.get_backend().fetchone(
        "SELECT code_hash, created_at, expires_at, attempts, consumed_at "
        "FROM app_reset_codes WHERE email = ? AND kind = 'signup'", (email,))


def send_signup_code(email: str):
    """Send a 6-digit code to a pending sign-up; returns (ok, message)."""
    email = (email or "").strip().lower()
    if not EMAIL_RE.match(email):
        return False, "That email address does not look valid."
    if _find_by_email(email):
        return False, "This email is already registered — please sign in (a forgotten password can be reset with an emailed code)."
    if not mailer.configured():
        return False, "Mail service is not configured, so no code can be sent yet."
    row = _signup_row(email)
    if row and not row[4]:
        try:
            sent_at = time.mktime(time.strptime(str(row[1]), "%Y-%m-%d %H:%M:%S"))
        except Exception:
            sent_at = 0
        left = int(EMAIL_CODE_RESEND_SECONDS - (time.time() - sent_at))
        if left > 0:
            return False, "Too soon — please wait %d seconds." % left
    code = generate_email_code()
    now = time.time()
    storage_backend.get_backend().execute(
        "INSERT INTO app_reset_codes "
        "(email, code_hash, kind, created_at, expires_at, attempts, consumed_at) "
        "VALUES (?, ?, 'signup', ?, ?, 0, '') "
        "ON CONFLICT (email, kind) DO UPDATE SET code_hash = excluded.code_hash, "
        "created_at = excluded.created_at, expires_at = excluded.expires_at, "
        "attempts = 0, consumed_at = ''",
        (email, hash_password(code),
         time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
         time.strftime("%Y-%m-%d %H:%M:%S",
                       time.localtime(now + EMAIL_CODE_TTL_MINUTES * 60))))
    ok, msg = mailer.send_code(email, code, EMAIL_CODE_TTL_MINUTES)
    if not ok:
        # Drop the row so a failed send does not leave the user stuck on cooldown
        try:
            storage_backend.get_backend().execute(
                "DELETE FROM app_reset_codes WHERE email = ? AND kind = 'signup'", (email,))
        except Exception:
            pass
        return False, msg
    return True, "Code sent to %s" % email


def verify_signup_code(email: str, code: str):
    """Check a sign-up code and consume it; returns (ok, message)."""
    email = (email or "").strip().lower()
    row = _signup_row(email)
    if not row:
        return False, "Request a code first."
    code_hash, _created, expires_at, attempts, consumed = row
    if consumed:
        return False, "That code was already used — request a new one."
    if expires_at and str(expires_at) < time.strftime("%Y-%m-%d %H:%M:%S"):
        return False, "That code has expired — request a new one."
    if int(attempts or 0) >= EMAIL_CODE_MAX_ATTEMPTS:
        return False, "Too many wrong attempts — request a new code."
    if not verify_password(str(code or "").strip(), code_hash):
        storage_backend.get_backend().execute(
            "UPDATE app_reset_codes SET attempts = attempts + 1 "
            "WHERE email = ? AND kind = 'signup'", (email,))
        return False, "Incorrect code."
    storage_backend.get_backend().execute(
        "UPDATE app_reset_codes SET consumed_at = ? WHERE email = ? AND kind = 'signup'",
        (time.strftime("%Y-%m-%d %H:%M:%S"), email))
    return True, "Verified"


# ===================== demo portfolio (only on an explicit click) =====================
def demo_holdings():
    """The bundled 6-ticker sample portfolio (empty list if the file is missing).

    A new account is deliberately NOT seeded with this: an account should only
    contain the user's own holdings, and seeding it would show a fictitious
    market value that looks like their money. This is only the data source for
    the "Load demo portfolio" button, which the user chooses to press.
    """
    path = os.path.join(storage.BASE_DIR, "portfolio_configs", "default.json")
    try:
        import json
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [h for h in (data.get("holdings") or [])
                if isinstance(h, dict) and h.get("code")]
    except Exception:
        return []


def load_demo_portfolio(profile: str) -> bool:
    """Write the demo holdings into the given profile.

    The caller must confirm the portfolio is empty and has no trade log;
    this function only writes.

    Right after writing the holdings we create the cost basis: cost is replayed
    from the trade log, so holdings without a trade have no cost and the home
    card can only show a dash. Latest available price is used here, and the user
    can re-set it later from the trade page.
    """
    holdings = demo_holdings()
    if not holdings:
        return False
    storage.save_profile(profile, holdings,
                         version_kind="baseline",
                         version_message="Demo portfolio loaded (sample data)")
    try:
        import opening_cost
        result = opening_cost.ensure_opening_cost(profile, holdings)
        st.session_state["_import_cost_notice"] = opening_cost.cost_notice(result)
    except Exception:
        # A failed cost basis must not undo "holdings are written": the page
        # will simply report the missing cost.
        st.session_state["_import_cost_notice"] = ""
    return True


# ===================== sign-in screen =====================
def _fails() -> int:
    return int(st.session_state.get("_login_fails", 0) or 0)


def _locked_left() -> int:
    until = float(st.session_state.get("_login_lock_until", 0) or 0)
    return max(0, int(until - time.time()))


def _render_reset_form() -> None:
    """Forgot password: email → emailed code → new password, in two steps."""
    if st.session_state.get("_reset_stage", "email") == "email":
        email = st.text_input("Registered email", key="reset_email_input",
                              placeholder="you@example.com")
        if st.button("Send verification code", key="btn_reset_send",
                     use_container_width=True):
            good, msg = send_reset_code(email)
            if good:
                st.session_state["_reset_email"] = (email or "").strip().lower()
                st.session_state["_reset_stage"] = "code"
                st.rerun()
            else:
                st.error(msg)
        st.caption("The code is valid for %d minutes; one email can request one code "
                   "every %d seconds."
                   % (EMAIL_CODE_TTL_MINUTES, EMAIL_CODE_RESEND_SECONDS))
        return

    email = st.session_state.get("_reset_email", "")
    st.info("Code sent to %s — valid for %d minutes." % (email, EMAIL_CODE_TTL_MINUTES))
    code = st.text_input("6-digit code", key="reset_code_input", max_chars=6,
                         placeholder="000000")
    pwd = st.text_input("New password (at least %d characters)" % MIN_PASSWORD,
                        type="password", key="reset_pwd")
    pwd2 = st.text_input("Confirm new password", type="password", key="reset_pwd2")
    if st.button("Reset password", key="btn_reset_submit", use_container_width=True):
        if pwd != pwd2:
            st.error("The two new passwords do not match.")
        else:
            good, msg = reset_password_with_code(email, code, pwd)
            if good:
                for key in ("_reset_stage", "_reset_email"):
                    st.session_state.pop(key, None)
                st.success(msg + ".")
                st.rerun()
            else:
                st.error(msg)

    c1, c2 = st.columns(2)
    with c1:
        if st.button("Resend code", key="btn_reset_resend", use_container_width=True):
            good, msg = send_reset_code(email)
            if good:
                st.toast(msg)
            else:
                st.error(msg)
    with c2:
        if st.button("Use another email", key="btn_reset_change", use_container_width=True):
            for key in ("_reset_stage", "_reset_email"):
                st.session_state.pop(key, None)
            st.rerun()


def signup_verify_enabled() -> bool:
    """Whether sign-up verifies the email. SIGNUP_VERIFY overrides; otherwise it
    follows whether the mail service is configured.

    On demo day a flaky delivery can be worked around by setting SIGNUP_VERIFY=off
    in Secrets, which falls back to the plain form without any code change.
    """
    flag = ""
    try:
        flag = str(st.secrets.get("SIGNUP_VERIFY", "") or "")
    except Exception:
        flag = ""
    flag = (flag or os.environ.get("SIGNUP_VERIFY", "")).strip().lower()
    if flag in ("off", "0", "false", "no"):
        return False
    return mailer.configured()

def _render_register_plain() -> None:
    """Legacy form used when no mail service is configured, so sign-up never breaks."""
    with st.form("form_register", clear_on_submit=False):
        r_email = st.text_input("Email", key="reg_email",
                                placeholder="you@example.com")
        r_name = st.text_input("Display name (optional)", key="reg_name")
        r_pwd = st.text_input("Password (at least %d characters)" % MIN_PASSWORD,
                              type="password", key="reg_pwd")
        r_pwd2 = st.text_input("Confirm password", type="password", key="reg_pwd2")
        ok2 = st.form_submit_button("Create account", use_container_width=True)
    if ok2:
        if r_pwd != r_pwd2:
            st.error("The two passwords do not match.")
        else:
            good, msg, user = register(r_email, r_pwd, r_name)
            if good:
                _set_user((user["id"], user["email"], user["name"]))
                st.rerun()
            else:
                st.error(msg)
    st.caption("Graduation-project demo build: accounts keep each user's data apart; "
               "a forgotten password can be reset with an emailed code.")


def _render_register_tab() -> None:
    """Sign-up: send a code, then create the account; falls back to the legacy form."""
    if not signup_verify_enabled():
        _render_register_plain()
        return

    if st.session_state.get("_signup_stage", "email") == "email":
        with st.form("form_signup_email", clear_on_submit=False):
            email = st.text_input("Email", key="su_email", placeholder="you@example.com")
            name = st.text_input("Display name (optional)", key="su_name")
            send = st.form_submit_button("Send verification code", use_container_width=True)
        if send:
            good, msg = send_signup_code(email)
            if good:
                st.session_state["_signup_email"] = (email or "").strip().lower()
                st.session_state["_signup_name"] = (name or "").strip()
                st.session_state["_signup_stage"] = "code"
                st.rerun()
            else:
                st.error(msg)
        st.caption("Sign-up verifies the email: enter the 6-digit code you receive. "
                   "Unverified addresses never reach the account table.")
        return

    email = st.session_state.get("_signup_email", "")
    st.info("Code sent to %s — valid for %d minutes." % (email, EMAIL_CODE_TTL_MINUTES))
    with st.form("form_signup_code", clear_on_submit=False):
        code = st.text_input("6-digit code", key="su_code", max_chars=6,
                             placeholder="000000")
        pwd = st.text_input("Password (at least %d characters)" % MIN_PASSWORD,
                            type="password", key="su_pwd")
        pwd2 = st.text_input("Confirm password", type="password", key="su_pwd2")
        done = st.form_submit_button("Create account", use_container_width=True)
    if done:
        if pwd != pwd2:
            st.error("The two passwords do not match.")
        elif len(pwd or "") < MIN_PASSWORD:
            st.error("Password must be at least %d characters." % MIN_PASSWORD)
        else:
            good, msg = verify_signup_code(email, code)
            if not good:
                st.error(msg)
            else:
                good2, msg2, user = register(email, pwd,
                                             st.session_state.get("_signup_name", ""))
                if good2:
                    for key in ("_signup_stage", "_signup_email", "_signup_name"):
                        st.session_state.pop(key, None)
                    _set_user((user["id"], user["email"], user["name"]))
                    st.rerun()
                else:
                    st.error(msg2)
                    if "already registered" in msg2:
                        for key in ("_signup_stage", "_signup_email", "_signup_name"):
                            st.session_state.pop(key, None)

    c1, c2 = st.columns(2)
    with c1:
        if st.button("Resend code", key="btn_resend_code", use_container_width=True):
            good, msg = send_signup_code(email)
            if good:
                st.toast(msg)
            else:
                st.error(msg)
    with c2:
        if st.button("Use another email", key="btn_change_email", use_container_width=True):
            for key in ("_signup_stage", "_signup_email", "_signup_name"):
                st.session_state.pop(key, None)
            st.rerun()


def _render_login() -> bool:
    _, mid, _ = st.columns([1, 1.15, 1])
    with mid:
        st.markdown("### 📈 Portfolio Monitor & Rebalancing System")
        st.caption("Sign in first — your portfolios, trades and versions stay with your own account.")

        left = _locked_left()
        if left > 0:
            st.warning("Too many attempts. Please wait %d seconds." % left)

        tab_login, tab_reg = st.tabs(["Sign in", "Create account"])

        with tab_login:
            with st.form("form_login", clear_on_submit=False):
                email = st.text_input("Email", key="login_email",
                                      placeholder="you@example.com")
                pwd = st.text_input("Password", type="password", key="login_pwd")
                ok = st.form_submit_button("Sign in", use_container_width=True)
            if ok:
                if _locked_left() > 0:
                    st.error("Please wait a moment and try again.")
                elif not email or not pwd:
                    st.error("Enter both email and password.")
                else:
                    good, msg, user = authenticate(email, pwd)
                    if good:
                        st.session_state["_login_fails"] = 0
                        _set_user((user["id"], user["email"], user["name"]))
                        return True
                    fails = _fails() + 1
                    st.session_state["_login_fails"] = fails
                    if fails >= MAX_FAILS:
                        st.session_state["_login_lock_until"] = time.time() + LOCK_SECONDS
                        st.session_state["_login_fails"] = 0
                        st.error("Too many attempts. Please wait a minute.")
                    else:
                        st.error(msg)
            with st.expander("Forgot password? Reset with an emailed code"):
                _render_reset_form()

        with tab_reg:
            _render_register_tab()

        if mailer.configured():
            st.caption("Accounts keep each user's data apart; sign-up and password resets "
                       "both run on emailed verification codes.")
        else:
            st.caption("Graduation-project demo build: accounts keep data apart without "
                       "email verification; a forgotten password has to be reset by the developer.")
    return False


def _render_db_error(exc) -> None:
    """Friendly, retryable card when the cloud database is unreachable."""
    st.error("The cloud database is temporarily unreachable. Neon suspends when idle "
             "and needs a few seconds to wake up; a network hiccup can also fail one attempt.")
    st.caption("Try the Retry button below, or reload the page. Nothing that was already "
               "saved is lost.")
    if st.button("🔄 Retry", key="btn_db_retry", use_container_width=True):
        try:
            storage_backend.healthcheck(force=True)
        except Exception:
            pass
        st.rerun()
    with st.expander("Technical detail (for troubleshooting)"):
        st.code("%s: %s" % (type(exc).__name__, str(exc)[:300]), language="text")


def require_login():
    """Call right at the top of the entry script: no-op without a database."""
    try:
        needed = auth_required()
    except Exception as exc:          # database unreachable: show a retry card instead of a crash
        _render_db_error(exc)
        st.stop()
        return None
    if not needed:
        return None
    user = current_user()
    if user:
        return user
    if _render_login():
        st.rerun()
    st.stop()


def account_panel() -> None:
    user = current_user()
    if not user:
        return
    st.divider()
    st.caption("👤 %s" % user["email"])
    with st.expander("🔐 Account security"):
        st.caption("If you forget the password, use 'Forgot password' on the sign-in page "
                   "and enter the code emailed to your registered address.")
        with st.form("form_chpwd"):
            old_pwd = st.text_input("Current password", type="password", key="chpwd_old")
            new_pwd = st.text_input("New password (at least %d characters)" % MIN_PASSWORD,
                                    type="password", key="chpwd_new")
            new_pwd2 = st.text_input("Confirm new password", type="password", key="chpwd_new2")
            ok_ch = st.form_submit_button("Change password", use_container_width=True)
        if ok_ch:
            if new_pwd != new_pwd2:
                st.error("The two new passwords do not match.")
            else:
                good, msg = change_password(user["email"], old_pwd, new_pwd)
                if good:
                    st.success(msg)
                else:
                    st.error(msg)
    if st.button("Sign out", use_container_width=True, key="btn_logout"):
        logout()
        st.rerun()
