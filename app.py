from __future__ import annotations

import hashlib
import hmac
import html
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import os

import bcrypt
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from otp_provider import OTPRejected, OTPUnavailable, configured_provider

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ELARIS_DATA_DIR", str(ROOT / "instance"))).resolve()
DB_PATH = DATA_DIR / "elaris.sqlite3"
TEMPLATES = ROOT / "templates"
COOKIE_NAME = "elaris_session"
SESSION_SECONDS = 8 * 60 * 60
ANON_SECONDS = 2 * 60 * 60
MAX_FORM_BYTES = 16384
FAILED_LOGINS: dict[str, deque[float]] = defaultdict(deque)
LOGIN_WINDOW = 15 * 60
LOGIN_LIMIT = 5
DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(rounds=12))
TEMPLATE_TOKEN = re.compile(r"\{\{([a-z_]+)\}\}")


@contextmanager
def connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def migrate_legacy_users():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    try:
        exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
        if not exists:
            return
        columns = {row[1]: row for row in db.execute('PRAGMA table_info(users)')}
        legacy = {'id', 'name', 'email', 'password_hash', 'role', 'created_at'}
        if set(columns) != legacy:
            required = legacy | {'phone', 'email_verified'}
            if not required.issubset(columns):
                raise RuntimeError('Unsupported account schema. Back up the database before upgrading.')
            return
        custom = db.execute("SELECT name FROM sqlite_master WHERE tbl_name='users' AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
        if custom:
            raise RuntimeError('Custom account indexes or triggers need a manual migration.')
        backup = DATA_DIR / f"elaris-before-otp-{int(time.time())}-{secrets.token_hex(3)}.sqlite3"
        copy = sqlite3.connect(backup)
        try:
            db.backup(copy)
        finally:
            copy.close()
        db.execute('PRAGMA foreign_keys = OFF')
        db.execute('BEGIN IMMEDIATE')
        db.execute("""CREATE TABLE users_otp_upgrade (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT UNIQUE COLLATE NOCASE,
            phone TEXT UNIQUE,
            password_hash BLOB,
            email_verified INTEGER NOT NULL DEFAULT 0 CHECK(email_verified IN (0,1)),
            role TEXT NOT NULL CHECK(role IN ('admin', 'customer')),
            created_at INTEGER NOT NULL,
            CHECK(email IS NOT NULL OR phone IS NOT NULL),
            CHECK(password_hash IS NULL OR email IS NOT NULL)
        )""")
        db.execute("""INSERT INTO users_otp_upgrade(id,name,email,password_hash,role,created_at)
                      SELECT id,name,email,password_hash,role,created_at FROM users""")
        db.execute('DROP TABLE users')
        db.execute('ALTER TABLE users_otp_upgrade RENAME TO users')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise RuntimeError('Account migration failed its integrity check.')
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db():
    migrate_legacy_users()
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE COLLATE NOCASE,
                phone TEXT UNIQUE,
                password_hash BLOB,
                email_verified INTEGER NOT NULL DEFAULT 0 CHECK(email_verified IN (0,1)),
                role TEXT NOT NULL CHECK(role IN ('admin', 'customer')),
                created_at INTEGER NOT NULL,
                CHECK(email IS NOT NULL OR phone IS NOT NULL),
                CHECK(password_hash IS NULL OR email IS NOT NULL)
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                csrf TEXT NOT NULL,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS enquiries (
                id INTEGER PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('new', 'completed')),
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_sessions_expiry ON sessions(expires_at);
            CREATE INDEX IF NOT EXISTS idx_enquiries_customer ON enquiries(customer_id);
            CREATE TABLE IF NOT EXISTS otp_challenges (
                id TEXT PRIMARY KEY,
                session_hash TEXT NOT NULL REFERENCES sessions(token_hash) ON DELETE CASCADE,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                destination TEXT NOT NULL,
                channel TEXT NOT NULL CHECK(channel IN ('sms','email')),
                purpose TEXT NOT NULL CHECK(purpose IN ('login','link')),
                verification_sid TEXT NOT NULL,
                display_name TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                state TEXT NOT NULL CHECK(state IN ('pending','checking','used','failed'))
            );
            CREATE INDEX IF NOT EXISTS idx_otp_session ON otp_challenges(session_hash);
            CREATE TABLE IF NOT EXISTS pending_registrations (
                challenge_id TEXT PRIMARY KEY REFERENCES otp_challenges(id) ON DELETE CASCADE,
                password_hash BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS password_reset_challenges (
                challenge_id TEXT PRIMARY KEY REFERENCES otp_challenges(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS otp_rate_events (
                bucket TEXT NOT NULL,
                key_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_otp_rate ON otp_rate_events(bucket,key_hash,created_at);
            CREATE TABLE IF NOT EXISTS app_flags (name TEXT PRIMARY KEY);
        """)
        first = db.execute("INSERT OR IGNORE INTO app_flags(name) VALUES('email_only_v1')")
        if first.rowcount:
            db.execute('DELETE FROM sessions')


def normalise_email(value: str) -> str:
    email = value.strip().casefold()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,185}\.[^@\s]{2,}", email):
        raise ValueError("Enter a valid email address.")
    return email


def validate_name(value: str) -> str:
    name = value.strip()
    if not 1 <= len(name) <= 100:
        raise ValueError("Enter your name (up to 100 characters).")
    return name


def validate_password(password: str) -> None:
    if len(password) < 12 or len(password.encode("utf-8")) > 72:
        raise ValueError("Use at least 12 characters and no more than 72 UTF-8 bytes.")


def create_user(name: str, email: str, password: str, role: str) -> int:
    name, email = validate_name(name), normalise_email(email)
    validate_password(password)
    if role not in {"admin", "customer"}:
        raise ValueError("Invalid account type.")
    password_hash = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=12))
    with connect() as db:
        cursor = db.execute(
            "INSERT INTO users(name,email,password_hash,role,created_at) VALUES(?,?,?,?,?)",
            (name, email, password_hash, role, int(time.time())),
        )
        return cursor.lastrowid


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def current_session(request: Request):
    token = request.cookies.get(COOKIE_NAME, "")
    if not token or len(token) > 128 or not token.isascii():
        return None
    with connect() as db:
        row = db.execute("""
            SELECT s.token_hash,s.user_id,s.csrf,s.expires_at,u.name,u.email,u.phone,u.email_verified,u.role,
                   CASE WHEN u.password_hash IS NULL THEN 0 ELSE 1 END AS has_password
            FROM sessions s LEFT JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.expires_at>?
        """, (token_hash(token), int(time.time()))).fetchone()
        return dict(row) if row else None


def new_session(response, user_id=None):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    duration = SESSION_SECONDS if user_id is not None else ANON_SECONDS
    now = int(time.time())
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        db.execute(
            "INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES(?,?,?,?)",
            (token_hash(token), user_id, csrf, now + duration),
        )
    secure_cookie = os.environ.get('ELARIS_SECURE_COOKIES', '').lower() in ('1', 'true', 'yes')
    response.set_cookie(COOKIE_NAME, token, max_age=duration, httponly=True, secure=secure_cookie, samesite="strict", path="/")
    return csrf


def delete_session(session):
    if session:
        with connect() as db:
            db.execute("DELETE FROM sessions WHERE token_hash=?", (session["token_hash"],))


def public_base_url():
    candidate = os.environ.get("ELARIS_PUBLIC_URL", "").strip().rstrip("/")
    try:
        parsed = urlsplit(candidate)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path or parsed.port not in (None, 443):
            return ""
        if not re.fullmatch(r"[A-Za-z0-9.-]+", parsed.hostname):
            return ""
        return "https://" + parsed.netloc.lower()
    except ValueError:
        return ""


def render(template_name: str, session=None, **values):
    template = (TEMPLATES / (template_name + ".html")).read_text(encoding="utf-8")
    descriptions = {
        "home": ("ELARIS | Packaged Drinking Water in Gujarat", "Explore ELARIS packaged drinking water in 200 ml, 500 ml and 1 litre sizes. Enquire about bulk supply and business partnerships."),
        "water": ("Products | ELARIS Packaged Drinking Water", "Explore 200 ml, 500 ml and 1 litre ELARIS packaged drinking water for businesses, hospitality and events."),
        "quality": ("Quality Assurance | ELARIS", "Learn how to request ELARIS product, packaging, quality testing and regulatory information."),
        "company": ("About Us | ELARIS Foods and Beverages LLP", "Discover ELARIS Foods and Beverages LLP, a packaged drinking water company in Gujarat."),
        "owner": ("Leadership | ELARIS", "Learn about the people behind ELARIS Foods and Beverages LLP."),
        "business": ("Business Partnerships | ELARIS", "Discuss bulk water bottle supply, hospitality and corporate requirements with ELARIS."),
        "dealership": ("Dealership Enquiries | ELARIS", "Enquire about ELARIS packaged drinking water distribution and dealership opportunities."),
        "contact": ("Contact ELARIS | Product and Bulk Enquiries", "Contact ELARIS Foods and Beverages LLP for product, dealership, corporate and bulk enquiries."),
        "faq": ("Frequently Asked Questions | ELARIS", "Find answers about ELARIS products, locations and business enquiries."),
        "privacy": ("Privacy Information | ELARIS", "Read how this ELARIS website handles contact and customer account information."),
        "terms": ("Website Terms | ELARIS", "Read the ELARIS website terms and information about enquiries."),
    }
    title, description = descriptions.get(template_name, ("Customer account | ELARIS", "ELARIS customer account and enquiries."))
    values["page_title"] = field(title)
    values["meta_description"] = field(description)
    base = public_base_url()
    path = {"home": "/", "water": "/water", "quality": "/quality", "company": "/company", "owner": "/owner", "business": "/business", "dealership": "/dealership", "contact": "/contact", "faq": "/faq", "privacy": "/privacy", "terms": "/terms"}.get(template_name)
    meta = '<meta property="og:type" content="website"><meta property="og:title" content="' + field(title) + '"><meta property="og:description" content="' + field(description) + '">'
    if base and path:
        url = field(base + path)
        meta += '<link rel="canonical" href="' + url + '"><meta property="og:url" content="' + url + '">'
    if not path or not base:
        meta += '<meta name="robots" content="noindex, nofollow">'
    values["seo_meta"] = meta
    values["account_nav"] = (
        '<a href="/dashboard">Dashboard</a>'
        if session and session.get("user_id") else '<a href="/login">Sign in</a>'
    )
    return TEMPLATE_TOKEN.sub(lambda match: str(values.get(match.group(1), "")), template)


def field(value) -> str:
    return html.escape(str(value), quote=True)


def notice(message: str) -> str:
    return '<p class="form-error" role="alert">' + field(message) + "</p>" if message else ""


def login_response(request: Request, template: str, message="", name="", email="", status=200):
    session = current_session(request)
    response = HTMLResponse("", status_code=status)
    csrf = session["csrf"] if session else new_session(response)
    response.body = render(
        template, session, csrf=field(csrf), error=notice(message),
        name=field(name), email=field(email),
    ).encode("utf-8")
    response.headers["content-length"] = str(len(response.body))
    return response


async def form_values(request: Request):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].lower()
    if content_type != "application/x-www-form-urlencoded":
        raise ValueError("Unsupported form format.")
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > MAX_FORM_BYTES:
                raise ValueError("The form is too large.")
        except ValueError:
            raise ValueError("The form is too large or invalid.") from None
    chunks = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_FORM_BYTES:
            raise ValueError("The form is too large.")
        chunks.append(chunk)
    body = b"".join(chunks)
    try:
        parsed = parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=True, max_num_fields=20)
    except (UnicodeDecodeError, ValueError):
        raise ValueError("Invalid form data.") from None
    if any(len(values) != 1 for values in parsed.values()):
        raise ValueError("Invalid form data.")
    return {key: values[0] for key, values in parsed.items()}


def csrf_valid(request: Request, session, values) -> bool:
    origin = request.headers.get("origin")
    origin_ok = True
    if origin:
        try:
            supplied = urlsplit(origin)
            expected = urlsplit(str(request.base_url))
            origin_ok = (supplied.scheme, supplied.netloc) == (expected.scheme, expected.netloc)
        except ValueError:
            origin_ok = False
    csrf = values.get("csrf", "")
    token_ok = bool(session and csrf and csrf.isascii() and hmac.compare_digest(session["csrf"], csrf))
    valid = origin_ok and token_ok
    if not valid and os.environ.get('ELARIS_DEBUG_CSRF') == '1':
        # Diagnose locally without printing cookies, form values, URLs, or tokens.
        print(f'ELARIS form check: origin_ok={origin_ok}, session_present={bool(session)}, token_present={bool(csrf)}, token_matches={token_ok}', flush=True)
    return valid


def login_limited(address: str) -> bool:
    now = time.monotonic()
    attempts = FAILED_LOGINS[address]
    while attempts and attempts[0] < now - LOGIN_WINDOW:
        attempts.popleft()
    return len(attempts) >= LOGIN_LIMIT


def normalise_phone(value: str) -> str:
    raw = value.strip()
    if not raw or re.search(r'[^0-9+()\s-]', raw) or raw.count('+') > 1 or ('+' in raw and not raw.startswith('+')):
        raise ValueError('Enter a valid mobile number with its country code.')
    number = re.sub(r'[()\s-]', '', raw)
    if re.fullmatch(r'[6-9][0-9]{9}', number):
        number = '+91' + number
    elif re.fullmatch(r'91[6-9][0-9]{9}', number):
        number = '+' + number
    if not re.fullmatch(r'\+[1-9][0-9]{7,14}', number):
        raise ValueError('Enter a valid mobile number with its country code.')
    return number


def otp_provider(channel: str):
    return configured_provider(DATA_DIR, channel)


def otp_rate_allowed(address: str, channel: str, destination: str) -> bool:
    now = int(time.time())
    ip_key = hashlib.sha256(address.encode('utf-8')).hexdigest()
    destination_key = hashlib.sha256((channel + ':' + destination).encode('utf-8')).hexdigest()
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM otp_rate_events WHERE created_at < ?', (now - 86400,))
        per_ip = db.execute("SELECT COUNT(*) FROM otp_rate_events WHERE bucket='ip' AND key_hash=? AND created_at>?", (ip_key, now - 3600)).fetchone()[0]
        per_target = db.execute("SELECT COUNT(*) FROM otp_rate_events WHERE bucket='destination' AND key_hash=? AND created_at>?", (destination_key, now - 600)).fetchone()[0]
        if per_ip >= 10 or per_target >= 3:
            return False
        db.executemany('INSERT INTO otp_rate_events(bucket,key_hash,created_at) VALUES(?,?,?)', [
            ('ip', ip_key, now), ('destination', destination_key, now),
        ])
    return True


def otp_request_response(request: Request, channel: str, purpose: str, message='', destination='', name='', status=200):
    session = current_session(request)
    response = HTMLResponse('', status_code=status)
    csrf = session['csrf'] if session else new_session(response)
    email = channel == 'email'
    linking = purpose == 'link'
    read_only = bool(linking and email and session and session.get('email'))
    if read_only:
        destination = session['email']
    try:
        otp_provider(channel)
        available = ''
        send_disabled = ''
    except OTPUnavailable:
        available = '<p class="form-note">One-time codes are not available yet. Please contact ELARIS for assistance.</p>'
        send_disabled = 'disabled'
    name_field = '' if linking or purpose == 'reset' else ('<label for="otp-name">Your name <span class="optional-label">(optional)</span>'
        '<input id="otp-name" name="name" autocomplete="name" maxlength="100" value="' + field(name[:100]) + '"></label>')
    values = {
        'heading': 'Reset your password.' if purpose == 'reset' else 'Verify your email.' if linking and email else 'Add your mobile number.' if linking else 'Continue with an email code.' if email else 'Continue with a mobile code.',
        'description': 'Enter the details below and we will send a one-time code.',
        'form_title': 'Password recovery' if purpose == 'reset' else 'Email verification' if email else 'Mobile verification',
        'input_label': 'Email address' if email else 'Mobile number',
        'input_type': 'email' if email else 'tel',
        'input_autocomplete': 'email' if email else 'tel',
        'input_placeholder': 'you@example.com' if email else '+91 98765 43210',
        'destination': field(destination[:254]),
        'readonly': 'readonly' if read_only else '',
        'name_field': name_field,
        'channel': channel,
        'purpose': purpose,
        'csrf': field(csrf),
        'error': notice(message),
        'availability': available,
        'send_disabled': send_disabled,
        'back_url': '/dashboard' if linking else '/login',
        'back_label': 'Back to dashboard' if linking else 'Back to sign in',
    }
    response.body = render('otp_request', session, **values).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


def otp_check_response(request: Request, challenge, message='', status=200):
    session = current_session(request)
    if not session:
        return PlainTextResponse('The form expired. Start again.', status_code=403)
    response = HTMLResponse('', status_code=status)
    response.body = render('otp_verify', session,
        heading='Check your email.' if challenge['channel'] == 'email' else 'Check your phone.',
        destination=field(challenge['destination']),
        challenge_id=field(challenge['id']),
        csrf=field(session['csrf']),
        error=notice(message),
        back_url='/account/link?channel=' + challenge['channel'] if challenge['purpose'] == 'link' else '/auth/reset' if challenge['purpose'] == 'reset' else '/auth/otp?channel=' + challenge['channel'],
    ).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


def enquiry_rows(user_id=None):
    with connect() as db:
        if user_id is None:
            return db.execute("""
                SELECT e.*,u.name,u.email,u.phone FROM enquiries e
                JOIN users u ON u.id=e.customer_id ORDER BY e.created_at DESC,e.id DESC
            """).fetchall()
        return db.execute("""
            SELECT e.*,u.name,u.email,u.phone FROM enquiries e
            JOIN users u ON u.id=e.customer_id
            WHERE e.customer_id=? ORDER BY e.created_at DESC,e.id DESC
        """, (user_id,)).fetchall()


def dashboard_content(session):
    csrf = field(session["csrf"])
    is_admin = session["role"] == "admin"
    identity = session.get("email") or session.get("phone") or ""
    role_label = "ADMIN DASHBOARD" if is_admin else "CUSTOMER DASHBOARD"
    title = "Business enquiries." if is_admin else "Your enquiries."
    description = "Review and update customer enquiries." if is_admin else "Send an enquiry and follow its status."
    head = (
        '<section class="dashboard-section"><div class="container"><div class="dashboard-top"><div>'
        '<p class="eyebrow"><span></span> ' + role_label + '</p><h1>' + title + '</h1><p>Signed in as '
        + field(session["name"]) + ' · ' + field(identity) + '</p><p>' + description + '</p></div>'
        '<form action="/logout" method="post"><input type="hidden" name="csrf" value="' + csrf
        + '"><button class="button button-secondary" type="submit">Sign out</button></form></div>'
    )
    if is_admin:
        rows = enquiry_rows()
        form = ""
    else:
        rows = enquiry_rows(session["user_id"])
        account_links = []
        if not session.get('email'):
            account_links.append('<a href="/account/link?channel=email">Add and verify an email address</a>')
        elif not session.get('email_verified'):
            account_links.append('<a href="/account/link?channel=email">Verify email for code sign-in</a>')
        account_actions = '<div class="account-actions">' + ''.join(account_links) + '</div>' if account_links else ''
        form = (
            '<div class="dashboard-grid"><div class="dashboard-box"><h2>Send a business enquiry</h2>'
            '<p>Share your requirements with the ELARIS team.</p><form class="enquiry-form" action="/dashboard/enquiries" method="post">'
            '<input type="hidden" name="csrf" value="' + csrf + '">'
            '<label for="subject">Subject<input id="subject" name="subject" maxlength="120" required></label>'
            '<label for="message">Your requirements<textarea id="message" name="message" rows="5" maxlength="4000" required '
            'placeholder="Include your quantity, location and questions."></textarea></label>'
            '<button class="button button-primary" type="submit">Submit enquiry</button></form></div>'
            '<div class="dashboard-box"><h2>Account</h2><p>' + field(session["name"]) + '<br>' + field(identity)
            + '</p><p>Your enquiries are visible to you and the ELARIS admin team.</p>' + account_actions + '</div></div>'
        )
    heading = '<h2 class="dashboard-list-title">' + ("All enquiries" if is_admin else "Your submitted enquiries") + '</h2>'
    if not rows:
        listing = '<div class="dashboard-empty">No enquiries yet.</div>'
    else:
        items = []
        for row in rows:
            day = datetime.fromtimestamp(row["created_at"], timezone.utc).strftime("%d %b %Y")
            status = "New" if row["status"] == "new" else "Completed"
            customer = '<span>' + field(row["name"]) + ' · ' + field(row["email"] or row["phone"] or '') + '</span>' if is_admin else ""
            action = ""
            if is_admin:
                target = "completed" if row["status"] == "new" else "new"
                label = "Mark completed" if target == "completed" else "Reopen"
                action = (
                    '<form method="post" action="/dashboard/enquiries/' + str(row["id"]) + '/status">'
                    '<input type="hidden" name="csrf" value="' + csrf + '">'
                    '<input type="hidden" name="status" value="' + target + '">'
                    '<button class="button button-secondary" type="submit">' + label + '</button></form>'
                )
            items.append(
                '<article class="dashboard-item"><h3>' + field(row["subject"]) + '</h3>'
                '<div class="dashboard-meta">' + customer + '<span>' + day + ' UTC</span>'
                '<span class="dashboard-status">' + status + '</span></div><p>' + field(row["message"]) + '</p>'
                + action + '</article>'
            )
        listing = '<div class="dashboard-list">' + "".join(items) + '</div>'
    return head + form + heading + listing + '</div></section>'


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(title="ELARIS", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    # no-referrer makes browsers send Origin: null for form submissions,
    # which correctly fails the CSRF origin check. Same-origin still withholds
    # referrers from other sites while allowing our forms to send their origin.
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=3600"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return HTMLResponse(render("home", current_session(request)))


@app.get("/water", response_class=HTMLResponse)
def water_page(request: Request):
    return HTMLResponse(render("water", current_session(request)))


@app.get("/company", response_class=HTMLResponse)
def company_page(request: Request):
    return HTMLResponse(render("company", current_session(request)))


@app.get("/owner", response_class=HTMLResponse)
def owner_page(request: Request):
    return HTMLResponse(render("owner", current_session(request)))


@app.get("/business", response_class=HTMLResponse)
def business_page(request: Request):
    return HTMLResponse(render("business", current_session(request)))


@app.get("/faq", response_class=HTMLResponse)
def faq_page(request: Request):
    return HTMLResponse(render("faq", current_session(request)))


@app.get("/contact", response_class=HTMLResponse)
def contact_page(request: Request):
    return HTMLResponse(render("contact", current_session(request)))


@app.get("/quality", response_class=HTMLResponse)
def quality_page(request: Request):
    return HTMLResponse(render("quality", current_session(request)))


@app.get("/dealership", response_class=HTMLResponse)
def dealership_page(request: Request):
    return HTMLResponse(render("dealership", current_session(request)))


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return HTMLResponse(render("privacy", current_session(request)))


@app.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return HTMLResponse(render("terms", current_session(request)))


@app.post("/contact")
async def contact_fallback():
    return PlainTextResponse("No message was sent. Please email elarisfoodsandbeverages@gmail.com or call +91 63534 72789.", status_code=503)


@app.get("/robots.txt")
def robots():
    base = public_base_url()
    body = "User-agent: *\nDisallow: /\n" if not base else "User-agent: *\nDisallow: /dashboard\nDisallow: /account/\nDisallow: /auth/\nDisallow: /login\nDisallow: /signup\nSitemap: " + base + "/sitemap.xml\n"
    return PlainTextResponse(body)


@app.get("/sitemap.xml")
def sitemap():
    base = public_base_url()
    if not base:
        return PlainTextResponse("Configure ELARIS_PUBLIC_URL to enable the sitemap.", status_code=503)
    urls = ["/", "/water", "/quality", "/company", "/owner", "/business", "/dealership", "/contact", "/faq", "/privacy", "/terms"]
    body = '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + ''.join('<url><loc>' + html.escape(base + path) + '</loc></url>' for path in urls) + '</urlset>'
    return Response(body, media_type="application/xml")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return login_response(request, "login")


@app.post("/login")
async def login_submit(request: Request):
    return PlainTextResponse("Password sign-in is disabled. Please sign in with an email code.", status_code=405)


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return login_response(request, "signup")


@app.post("/signup")
async def signup_submit(request: Request):
    return PlainTextResponse("Password registration is disabled. Please use an email code.", status_code=405)


@app.get('/auth/otp', response_class=HTMLResponse)
def otp_page(request: Request, channel: str = 'email'):
    if channel != 'email':
        return PlainTextResponse('Invalid sign-in method.', status_code=400)
    return otp_request_response(request, channel, 'login')


@app.get('/auth/reset', response_class=HTMLResponse)
def reset_page(request: Request):
    return RedirectResponse('/login', status_code=303)


@app.get('/account/link', response_class=HTMLResponse)
def account_link_page(request: Request, channel: str = 'email'):
    session = current_session(request)
    if not session or session.get('role') != 'customer':
        return RedirectResponse('/login', status_code=303)
    if channel != 'email':
        return PlainTextResponse('Email verification only.', status_code=400)
    if (channel == 'sms' and session.get('phone')) or (channel == 'email' and session.get('email_verified')):
        return RedirectResponse('/dashboard', status_code=303)
    return otp_request_response(request, channel, 'link')


@app.post('/auth/otp/start')
async def otp_start(request: Request):
    session = current_session(request)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the page and try again.', status_code=403)
    channel, purpose = values.get('channel', ''), values.get('purpose', '')
    if channel != 'email' or purpose not in ('login', 'link'):
        return PlainTextResponse('Invalid verification method.', status_code=400)
    if purpose == 'link' and session.get('role') != 'customer':
        return PlainTextResponse('Customer sign-in required.', status_code=403)
    raw_destination, raw_name = values.get('destination', ''), values.get('name', '')
    try:
        destination = normalise_email(raw_destination) if channel == 'email' else normalise_phone(raw_destination)
        name = validate_name(raw_name) if raw_name.strip() else 'Customer'
        if purpose == 'link':
            if channel == 'email' and session.get('email') and destination != session['email']:
                raise ValueError('Verify the email already on this account.')
            if channel == 'email' and session.get('email_verified'):
                raise ValueError('This email is already verified.')
            if channel == 'sms' and session.get('phone'):
                raise ValueError('This account already has a mobile number.')
    except ValueError as exc:
        return otp_request_response(request, channel, purpose, str(exc), raw_destination, raw_name, 400)
    try:
        provider = otp_provider(channel)
    except OTPUnavailable:
        return otp_request_response(request, channel, purpose, 'Email codes are not available yet. Please contact ELARIS for assistance.', raw_destination, raw_name, 503)
    address = request.client.host if request.client else 'local'
    if not otp_rate_allowed(address, channel, destination):
        return otp_request_response(request, channel, purpose, 'Too many code requests. Please wait and try again.', raw_destination, raw_name, 429)
    try:
        verification_sid = await run_in_threadpool(provider.start, destination, channel)
    except (OTPUnavailable, OTPRejected):
        return otp_request_response(request, channel, purpose, 'We could not send a code. Please try again later.', raw_destination, raw_name, 503)
    challenge_id = secrets.token_urlsafe(24)
    now = int(time.time())
    try:
        with connect() as db:
            db.execute('DELETE FROM otp_challenges WHERE expires_at<=?', (now,))
            db.execute("""INSERT INTO otp_challenges
                (id,session_hash,user_id,destination,channel,purpose,verification_sid,display_name,expires_at,attempts,state)
                VALUES(?,?,?,?,?,?,?,?,?,0,'pending')""",
                (challenge_id, session['token_hash'], session.get('user_id') if purpose == 'link' else None,
                 destination, channel, 'login' if purpose == 'reset' else purpose, verification_sid, name, now + 600))
            if purpose == 'reset':
                db.execute('INSERT INTO password_reset_challenges(challenge_id) VALUES(?)', (challenge_id,))
    except sqlite3.IntegrityError:
        return PlainTextResponse('Your session expired. Start again.', status_code=403)
    return otp_check_response(request, {'id': challenge_id, 'channel': channel, 'purpose': purpose, 'destination': destination})


@app.post('/auth/otp/check')
async def otp_check(request: Request):
    session = current_session(request)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the page and try again.', status_code=403)
    challenge_id, code = values.get('challenge_id', ''), values.get('code', '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', challenge_id) or not re.fullmatch(r'[0-9]{4,10}', code):
        return PlainTextResponse('Enter a valid code and try again.', status_code=400)
    now = int(time.time())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM otp_challenges WHERE id=? AND session_hash=?', (challenge_id, session['token_hash'])).fetchone()
        if not row or row['state'] != 'pending' or row['expires_at'] <= now or row['attempts'] >= 5:
            return PlainTextResponse('This code has expired or was already used. Start again.', status_code=400)
        challenge = dict(row)
        old_reset = db.execute('SELECT 1 FROM password_reset_challenges WHERE challenge_id=?', (challenge_id,)).fetchone()
        old_registration = db.execute('SELECT 1 FROM pending_registrations WHERE challenge_id=?', (challenge_id,)).fetchone()
        if challenge['channel'] != 'email' or old_reset or old_registration:
            db.execute("UPDATE otp_challenges SET state='failed' WHERE id=?", (challenge_id,))
            return PlainTextResponse('Please request a new email sign-in code.', status_code=400)
        db.execute("UPDATE otp_challenges SET state='checking', attempts=attempts+1 WHERE id=?", (challenge_id,))
    try:
        provider = otp_provider(challenge['channel'])
        approved = await run_in_threadpool(provider.check, challenge['verification_sid'], code, challenge['destination'], challenge['channel'])
    except OTPRejected:
        approved = False
    except OTPUnavailable:
        with connect() as db:
            db.execute("UPDATE otp_challenges SET state=CASE WHEN attempts>=5 THEN 'failed' ELSE 'pending' END WHERE id=? AND state='checking'", (challenge_id,))
        return otp_check_response(request, challenge, 'We could not check the code. Please try again.', 503)
    if not approved:
        with connect() as db:
            db.execute("UPDATE otp_challenges SET state=CASE WHEN attempts>=5 THEN 'failed' ELSE 'pending' END WHERE id=? AND state='checking'", (challenge_id,))
        return otp_check_response(request, challenge, 'That code is incorrect or expired. Please try again.', 400)

    result_error = ''
    set_password = False
    user_id = None
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute("""SELECT c.* FROM otp_challenges c JOIN sessions s ON s.token_hash=c.session_hash
            WHERE c.id=? AND c.session_hash=? AND c.state='checking' AND c.expires_at>? AND s.expires_at>?""",
            (challenge_id, session['token_hash'], int(time.time()), int(time.time()))).fetchone()
        if not current:
            return PlainTextResponse('This code has expired or was already used. Start again.', status_code=400)
        db.execute("UPDATE otp_challenges SET state='used' WHERE id=?", (challenge_id,))
        column = 'email' if challenge['channel'] == 'email' else 'phone'
        existing = db.execute('SELECT * FROM users WHERE ' + column + '=?', (challenge['destination'],)).fetchone()
        if challenge['purpose'] == 'link':
            if not session.get('user_id') or challenge['user_id'] != session['user_id'] or session.get('role') != 'customer':
                result_error = 'Your session changed. Please start again.'
            elif existing and existing['id'] != session['user_id']:
                result_error = 'These details are already linked to another account.'
            else:
                account = db.execute('SELECT * FROM users WHERE id=?', (session['user_id'],)).fetchone()
                if not account or (account['email'] and account['email'] != challenge['destination']):
                    result_error = 'Your account details changed. Please start again.'
                else:
                    db.execute('UPDATE users SET email=?, email_verified=1 WHERE id=?', (challenge['destination'], session['user_id']))
                    user_id = session['user_id']
        elif existing:
            user_id = existing['id']
            if not existing['email_verified']:
                # A verified mailbox owner reclaims a previously unverified account.
                db.execute('UPDATE users SET email_verified=1, password_hash=NULL, phone=NULL WHERE id=?', (user_id,))
                db.execute('DELETE FROM sessions WHERE user_id=?', (user_id,))
        else:
            cursor = db.execute("INSERT INTO users(name,email,email_verified,role,created_at) VALUES(?,?,1,'customer',?)",
                                (challenge['display_name'], challenge['destination'], int(time.time())))
            user_id = cursor.lastrowid
    if result_error:
        return otp_request_response(request, challenge['channel'], challenge['purpose'], result_error, status=400)
    if challenge['purpose'] == 'link':
        return RedirectResponse('/dashboard', status_code=303)
    delete_session(session)
    response = RedirectResponse('/dashboard', status_code=303)
    new_session(response, user_id)
    return response


@app.get('/account/password')
def account_password_page(request: Request):
    return RedirectResponse('/login', status_code=303)


@app.post('/account/password')
async def account_password_submit(request: Request):
    return PlainTextResponse('Password sign-in is disabled. Use an email code.', status_code=405)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request):
    session = current_session(request)
    if not session or not session.get("user_id"):
        return RedirectResponse("/login", status_code=303)
    return HTMLResponse(render("dashboard", session, dashboard_content=dashboard_content(session)))


@app.post("/dashboard/enquiries")
async def add_enquiry(request: Request):
    session = current_session(request)
    if not session or session.get("role") != "customer":
        return PlainTextResponse("Customer sign-in required.", status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse("Invalid form.", status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse("The form expired. Reload the dashboard and try again.", status_code=403)
    subject, message = values.get("subject", "").strip(), values.get("message", "").strip()
    if not 1 <= len(subject) <= 120 or not 1 <= len(message) <= 4000:
        return PlainTextResponse("Enter a subject and message within the stated limits.", status_code=400)
    with connect() as db:
        db.execute(
            "INSERT INTO enquiries(customer_id,subject,message,status,created_at) VALUES(?,?,?,'new',?)",
            (session["user_id"], subject, message, int(time.time())),
        )
    return RedirectResponse("/dashboard", status_code=303)


@app.post("/dashboard/enquiries/{enquiry_id}/status")
async def update_enquiry(request: Request, enquiry_id: int):
    session = current_session(request)
    if not session or session.get("role") != "admin":
        return PlainTextResponse("Admin sign-in required.", status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse("Invalid form.", status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse("The form expired. Reload the dashboard and try again.", status_code=403)
    status = values.get("status", "")
    if status not in {"new", "completed"}:
        return PlainTextResponse("Invalid status.", status_code=400)
    with connect() as db:
        result = db.execute("UPDATE enquiries SET status=? WHERE id=?", (status, enquiry_id))
        if result.rowcount == 0:
            return PlainTextResponse("Enquiry not found.", status_code=404)
    return RedirectResponse("/dashboard", status_code=303)


@app.post("/logout")
async def logout(request: Request):
    session = current_session(request)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse("Invalid form.", status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse("The form expired. Reload the dashboard and try again.", status_code=403)
    delete_session(session)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/", samesite="strict", httponly=True)
    return response
