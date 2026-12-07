from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager, closing, contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
import os

import bcrypt
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware
from otp_provider import OTPRejected, OTPUnavailable, SupabaseEmailOTP, configured_provider
from automatic_backups import start_backup_worker
from admin_mfa import AdminMFA, MFAError

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("ELARIS_DATA_DIR", str(ROOT / "instance"))).resolve()
DB_PATH = DATA_DIR / "elaris.sqlite3"
TEMPLATES = ROOT / "templates"
SITE_STYLESHEET = "/assets/styles.css?v=37"
COOKIE_NAME = "elaris_session"
SESSION_SECONDS = 8 * 60 * 60
ANON_SECONDS = 2 * 60 * 60
MAX_FORM_BYTES = 16384
FAILED_LOGINS: dict[str, deque[float]] = defaultdict(deque)
LOGIN_WINDOW = 15 * 60
LOGIN_LIMIT = 5
DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(rounds=12))
TEMPLATE_TOKEN = re.compile(r"\{\{([a-z_]+)\}\}")
logger = logging.getLogger("elaris")
admin_mfa = AdminMFA()
WATER_PRODUCTS = {
    '200ml': {'size': '200 ml', 'case': '48 bottles', 'image': 'bottle-200ml-supplied.png',
              'intro': 'A compact size to consider for meetings, events and guest service.'},
    '500ml': {'size': '500 ml', 'case': '24 bottles', 'image': 'bottle-500ml-natural.webp',
              'intro': 'A convenient size to consider for everyday use, events and workplaces.'},
    '1l': {'size': '1 litre', 'case': '12 bottles', 'image': 'bottle-1l-natural.webp',
           'intro': 'A larger bottle to consider for workplaces, hospitality and gatherings.'},
}
PARTNERSHIP_CATEGORIES = (
    'State Distributorship', 'Super Stockist', 'Regional Distributorship',
    'City Distributorship', 'District Distributorship', 'Wholesale Partnership',
    'Retail Distribution', 'Hospitality & Institutional Supply', 'Direct Bulk Purchase',
)
# Fields: key, label, type, required, maximum length, available choices.
BUSINESS_FORM_FIELDS = {
    'distribution': (
        ('name', 'Full name', 'text', True, 100, ()),
        ('company', 'Company / business name', 'text', True, 100, ()),
        ('phone', 'Mobile number', 'tel', True, 25, ()),
        ('email', 'Email address', 'email', True, 254, ()),
        ('city', 'City', 'text', True, 100, ()),
        ('state', 'State', 'text', True, 100, ()),
        ('pin', 'PIN code', 'text', True, 6, ()),
        ('business_type', 'Type of business', 'text', True, 120, ()),
        ('category', 'Interested partnership category', 'select', True, 100, PARTNERSHIP_CATEGORIES),
        ('network', 'Existing distribution network (if applicable)', 'textarea', False, 500, ()),
        ('territories', 'Markets or territories currently served', 'textarea', False, 500, ()),
        ('volume', 'Expected monthly requirement / estimated business volume', 'text', False, 200, ()),
        ('warehouse', 'Warehousing or storage facilities (if applicable)', 'textarea', False, 500, ()),
        ('additional', 'Additional business information', 'textarea', False, 1000, ()),
    ),
    'bulk': (
        ('company', 'Organisation / company name', 'text', True, 100, ()),
        ('name', 'Contact person', 'text', True, 100, ()),
        ('phone', 'Mobile number', 'tel', True, 25, ()),
        ('email', 'Email address', 'email', True, 254, ()),
        ('business_type', 'Business category', 'text', True, 120, ()),
        ('city', 'Delivery city', 'text', True, 100, ()),
        ('pin', 'Delivery PIN code', 'text', True, 6, ()),
        ('product', 'Required product size / pack configuration', 'select', True, 100,
         ('200 ml - case of 48', '500 ml - case of 24', '1 litre - case of 12', 'Other / discuss')),
        ('quantity', 'Estimated quantity per order', 'text', True, 120, ()),
        ('frequency', 'Frequency of requirement', 'text', True, 120, ()),
        ('start_date', 'Expected start date', 'date', False, 10, ()),
        ('additional', 'Additional requirements', 'textarea', False, 1000, ()),
    ),
}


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
            CREATE INDEX IF NOT EXISTS idx_enquiries_customer_created ON enquiries(customer_id, created_at);
            CREATE TABLE IF NOT EXISTS product_ratings (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                product_slug TEXT NOT NULL,
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (user_id, product_slug)
            );
            CREATE TABLE IF NOT EXISTS website_ratings (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS website_ratings_guest (
                session_hash TEXT PRIMARY KEY,
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS website_rating_rate_events (
                ip_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS website_daily_metrics (
                day TEXT PRIMARY KEY,
                page_views INTEGER NOT NULL DEFAULT 0,
                not_found INTEGER NOT NULL DEFAULT 0,
                server_errors INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_website_rating_rate ON website_rating_rate_events(ip_hash, created_at);
            CREATE TABLE IF NOT EXISTS account_enquiry_submissions (
                submission_hash TEXT PRIMARY KEY,
                customer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                enquiry_id INTEGER NOT NULL REFERENCES enquiries(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS public_enquiries (
                id INTEGER PRIMARY KEY,
                reference TEXT NOT NULL UNIQUE,
                submission_hash TEXT NOT NULL UNIQUE,
                session_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                company TEXT NOT NULL DEFAULT '',
                message TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS public_enquiry_rate_events (
                ip_hash TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_public_enquiry_rate ON public_enquiry_rate_events(ip_hash, created_at);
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
        public_columns = {row['name'] for row in db.execute('PRAGMA table_info(public_enquiries)')}
        session_columns = {row['name'] for row in db.execute('PRAGMA table_info(sessions)')}
        if 'admin_mfa' not in session_columns:
            db.execute('ALTER TABLE sessions ADD COLUMN admin_mfa INTEGER NOT NULL DEFAULT 0 CHECK(admin_mfa IN (0,1))')
        if 'status' not in public_columns:
            db.execute("ALTER TABLE public_enquiries ADD COLUMN status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new', 'completed'))")
        if 'notification_status' not in public_columns:
            db.execute("ALTER TABLE public_enquiries ADD COLUMN notification_status TEXT NOT NULL DEFAULT 'not_configured'")
        if 'enquiry_type' not in public_columns:
            db.execute("ALTER TABLE public_enquiries ADD COLUMN enquiry_type TEXT NOT NULL DEFAULT 'general'")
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
            SELECT s.token_hash,s.user_id,s.csrf,s.expires_at,s.admin_mfa,u.name,u.email,u.phone,u.email_verified,u.role,
                   CASE WHEN u.password_hash IS NULL THEN 0 ELSE 1 END AS has_password
            FROM sessions s LEFT JOIN users u ON u.id=s.user_id
            WHERE s.token_hash=? AND s.expires_at>?
        """, (token_hash(token), int(time.time()))).fetchone()
        # A public administrator session is valid only after a server-verified second factor.
        if row and row['role'] == 'admin' and public_base_url() and (not admin_mfa_enabled() or not row['admin_mfa']):
            return None
        return dict(row) if row else None


def new_session(response, user_id=None, *, admin_mfa_verified=False):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    duration = SESSION_SECONDS if user_id is not None else ANON_SECONDS
    now = int(time.time())
    with connect() as db:
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        db.execute(
            "INSERT INTO sessions(token_hash,user_id,csrf,expires_at,admin_mfa) VALUES(?,?,?,?,?)",
            (token_hash(token), user_id, csrf, now + duration, int(admin_mfa_verified)),
        )
    secure_cookie = bool(public_base_url()) or os.environ.get('ELARIS_SECURE_COOKIES', '').lower() in ('1', 'true', 'yes')
    response.set_cookie(COOKIE_NAME, token, max_age=duration, httponly=True, secure=secure_cookie, samesite="strict", path="/")
    return csrf


def delete_session(session):
    if session:
        admin_mfa.discard(session['token_hash'])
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


def admin_mfa_enabled():
    return os.environ.get('ELARIS_ENABLE_ADMIN_MFA', '').strip().lower() in ('1', 'true', 'yes')


ENQUIRY_PAGE_PATHS = {'contact': '/contact', 'partner': '/partner', 'bulk_supply': '/bulk-supply'}
ENQUIRY_PRODUCT_SIZES = ('200 ml', '500 ml', '1 litre')
ENQUIRY_RETURN_PATHS = {*ENQUIRY_PAGE_PATHS.values(), '/#enquiry-assistant',
    *('/contact?' + urlencode({'product': size}) for size in ENQUIRY_PRODUCT_SIZES),
    '/#rate-website'}


def signed_in(session):
    return bool(session and session.get('user_id'))


def rating_prompt_state(session):
    if not session:
        return 'guest'
    if session.get('role') == 'admin':
        return 'admin'
    with connect() as db:
        if signed_in(session):
            rated = db.execute('SELECT 1 FROM website_ratings WHERE user_id=?', (session['user_id'],)).fetchone()
            return 'rated-user' if rated else 'user'
        rated = db.execute('SELECT 1 FROM website_ratings_guest WHERE session_hash=?', (session['token_hash'],)).fetchone()
        return 'rated-guest' if rated else 'guest'


def contact_enquiry_path(product=''):
    return '/contact?' + urlencode({'product': product}) if product in ENQUIRY_PRODUCT_SIZES else '/contact'


def safe_enquiry_next(value):
    return value if value in ENQUIRY_RETURN_PATHS else ''


def enquiry_login_link(path, next_path):
    return path + ('&' if '?' in path else '?') + urlencode({'next': next_path}) if next_path else path


def enquiry_panel(template_name, session, values):
    if signed_in(session):
        form = (TEMPLATES / 'partials' / ('enquiry_' + template_name + '.html')).read_text(encoding='utf-8')
        return TEMPLATE_TOKEN.sub(lambda token: str(values.get(token.group(1), '')), form)
    next_path = values.get('enquiry_next', ENQUIRY_PAGE_PATHS[template_name])
    login = field(enquiry_login_link('/login', next_path))
    return ('<div class="enquiry-form"><h2>Sign in to make an enquiry.</h2>'
            '<p class="form-intro">Use a one-time email code to open this enquiry form.</p>'
            '<a class="button button-primary" href="' + login + '">Sign in to continue</a></div>')


def render(template_name: str, session=None, **values):
    template = (TEMPLATES / (template_name + ".html")).read_text(encoding="utf-8")
    values["site_stylesheet"] = SITE_STYLESHEET
    values["site_footer"] = (TEMPLATES / "partials" / "footer.html").read_text(encoding="utf-8")
    descriptions = {
        "home": ("ELARIS | Packaged Drinking Water", "Explore ELARIS water in 200 ml, 500 ml and 1 litre sizes. Enquire about bulk supply and business partnerships."),
        "water": ("Products | ELARIS Water", "Explore 200 ml, 500 ml and 1 litre ELARIS water for businesses, hospitality and events."),
        "quality": ("Quality Assurance | ELARIS", "Learn how to request ELARIS product, packaging, quality testing and regulatory information."),
        "company": ("About Us | ELARIS Foods and Beverages LLP", "Discover ELARIS Foods and Beverages LLP, a packaged drinking water brand."),
        "owner": ("Director | ELARIS", "Learn about the director of ELARIS Foods and Beverages LLP."),
        "business": ("Business Partnerships | ELARIS", "Discuss bulk water bottle supply, hospitality and corporate requirements with ELARIS."),
        "industries": ("Industries We Serve | ELARIS", "Explore ELARIS target markets for packaged drinking water and business partnerships."),
        "partner": ("Become a Business Partner | ELARIS", "Enquire about ELARIS distribution and business partnership opportunities."),
        "bulk_supply": ("Business & Institutional Supply | ELARIS", "Enquire about ELARIS packaged drinking water for your business or institution."),
        "contact": ("Contact ELARIS | Product and Bulk Enquiries", "Contact ELARIS Foods and Beverages LLP for product, dealership, corporate and bulk enquiries."),
        "faq": ("Frequently Asked Questions | ELARIS", "Find answers about ELARIS products, locations and business enquiries."),
        "privacy": ("Privacy Information | ELARIS", "Read how this ELARIS website handles contact and customer account information."),
        "terms": ("Website Terms | ELARIS", "Read the ELARIS website terms and information about enquiries."),
    }
    title, description = descriptions.get(template_name, ("Customer account | ELARIS", "ELARIS customer account and enquiries."))
    title = values.pop('seo_title', title)
    description = values.pop('seo_description', description)
    values["page_title"] = field(title)
    values["meta_description"] = field(description)
    base = public_base_url()
    path = values.pop('seo_path', None) or {"home": "/", "water": "/water", "quality": "/quality", "company": "/company", "owner": "/owner", "business": "/business", "industries": "/industries", "partner": "/partner", "bulk_supply": "/bulk-supply", "contact": "/contact", "faq": "/faq", "privacy": "/privacy", "terms": "/terms"}.get(template_name)
    meta = '<meta property="og:type" content="website"><meta property="og:title" content="' + field(title) + '"><meta property="og:description" content="' + field(description) + '">'
    if base and path:
        url = field(base + path)
        meta += '<link rel="canonical" href="' + url + '"><meta property="og:url" content="' + url + '">'
        meta += '<meta name="twitter:card" content="summary"><meta property="og:image" content="' + field(base + '/assets/elaris-logo.webp') + '">'
        if template_name == 'home':
            organisation = json.dumps({'@context': 'https://schema.org', '@type': 'Organization',
                'name': 'ELARIS Foods and Beverages LLP', 'url': base}, ensure_ascii=True).replace('<', '\\u003c')
            meta += '<script type="application/ld+json">' + organisation + '</script>'
    if not path or not base:
        meta += '<meta name="robots" content="noindex, nofollow">'
    values["seo_meta"] = meta
    values["account_nav"] = (
        '<a href="/dashboard">Dashboard</a>'
        if session and session.get("user_id") else '<a href="/login">Sign in</a>'
    )
    values.setdefault('signup_url', '/signup')
    values.setdefault('login_url', '/login')
    values['enquiry_access'] = ' data-enquiry-access="signed-in"' if signed_in(session) else ''
    values['site_footer'] = values['site_footer'].replace('{{rating_csrf}}', field(session['csrf']) if signed_in(session) else '').replace('{{rating_state}}', rating_prompt_state(session))
    if template_name in ENQUIRY_PAGE_PATHS:
        values['enquiry_panel'] = enquiry_panel(template_name, session, values)
    return TEMPLATE_TOKEN.sub(lambda match: str(values.get(match.group(1), "")), template)


def field(value) -> str:
    return html.escape(str(value), quote=True)


def notice(message: str) -> str:
    return '<p class="form-error" role="alert">' + field(message) + "</p>" if message else ""


def login_response(request: Request, template: str, message="", name="", email="", status=200):
    session = current_session(request)
    next_path = safe_enquiry_next(request.query_params.get('next', ''))
    if signed_in(session) and next_path:
        return RedirectResponse(next_path, status_code=303)
    response = HTMLResponse("", status_code=status)
    csrf = session["csrf"] if session else new_session(response)
    feedback = notice(message)
    if not feedback and template == 'login' and request.query_params.get('deleted') == '1':
        feedback = '<p class="form-note" role="status">Your account has been deleted.</p>'
    response.body = render(
        template, session, csrf=field(csrf), error=feedback,
        name=field(name), email=field(email), next_path=field(next_path),
        signup_url=field(enquiry_login_link('/signup', next_path)),
        login_url=field(enquiry_login_link('/login', next_path)),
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
            expected = urlsplit(public_base_url() or str(request.base_url))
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


def otp_request_response(request: Request, channel: str, purpose: str, message='', destination='', name='', status=200, next_path=''):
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
        'back_url': '/dashboard' if linking else field(enquiry_login_link('/login', next_path)),
        'next_path': field(next_path),
        'back_label': 'Back to dashboard' if linking else 'Back to sign in',
    }
    response.body = render('otp_request', session, **values).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


def otp_check_response(request: Request, challenge, message='', status=200, next_path=''):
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
        back_url='/account/link?channel=email' if challenge['purpose'] == 'link'
            else field(enquiry_login_link('/auth/otp?channel=email', next_path)),
        next_path=field(next_path),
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


def dashboard_content(session, public_page=1, public_search='', public_type='', account_values=None, account_error=''):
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
        account_values = account_values or {}
        account_links = []
        if not session.get('email'):
            account_links.append('<a href="/account/link?channel=email">Add and verify an email address</a>')
        elif not session.get('email_verified'):
            account_links.append('<a href="/account/link?channel=email">Verify email for code sign-in</a>')
        account_actions = '<div class="account-actions">' + ''.join(account_links) + '</div>' if account_links else ''
        form = (
            '<div class="dashboard-grid"><div class="dashboard-box"><h2>Send a business enquiry</h2>'
            '<p>Share your requirements with the ELARIS team.</p><form class="enquiry-form" action="/dashboard/enquiries" method="post">'
            + notice(account_error) +
            '<input type="hidden" name="csrf" value="' + csrf + '">'
            '<input type="hidden" name="submission_id" value="' + secrets.token_urlsafe(24) + '">'
            '<label for="subject">Subject<input id="subject" name="subject" maxlength="120" value="' + field(account_values.get('subject', '')) + '" required></label>'
            '<label for="message">Your requirements<textarea id="message" name="message" rows="5" maxlength="4000" required '
            'placeholder="Include your quantity, location and questions.">' + field(account_values.get('message', '')) + '</textarea></label>'
            '<button class="button button-primary" type="submit">Submit enquiry</button></form></div>'
            '<div class="dashboard-box"><h2>Account</h2><p>' + field(session["name"]) + '<br>' + field(identity)
            + '</p><p>Your enquiries are visible to you and the ELARIS admin team.</p>' + account_actions +
            '<details><summary>Delete account</summary><p>Deleting your account removes your details, account enquiries and signed-in ratings from this website. Website form enquiries are separate business records and may be retained. Your email may remain with our sign-in provider; contact us about those records.</p>'
            '<form class="enquiry-form" method="post" action="/account/delete">'
            '<input type="hidden" name="csrf" value="' + csrf + '">'
            '<label for="delete-confirmation">Type DELETE to confirm<input id="delete-confirmation" name="confirmation" autocomplete="off" required></label>'
            '<button class="button button-secondary" type="submit">Delete my account</button></form></details></div></div>'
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
    public_listing = ''
    rating_summary = ''
    metrics_summary = ''
    if is_admin:
        with connect() as db:
            rating_rows = db.execute('''SELECT rating, COUNT(*) AS count FROM (
                SELECT rating FROM website_ratings
                UNION ALL SELECT rating FROM website_ratings_guest
            ) GROUP BY rating''').fetchall()
        counts = {row['rating']: row['count'] for row in rating_rows}
        total_ratings = sum(counts.values())
        average = sum(stars * count for stars, count in counts.items()) / total_ratings if total_ratings else 0
        rating_summary = '<div class="dashboard-box"><h2>Website ratings</h2>'
        if total_ratings:
            rating_summary += '<p><strong>' + f'{average:.1f}' + ' out of 5</strong> · ' + str(total_ratings) + (' rating' if total_ratings == 1 else ' ratings') + '</p>'
            rating_summary += '<ul>' + ''.join('<li>' + str(stars) + (' star: ' if stars == 1 else ' stars: ') + str(counts.get(stars, 0)) + '</li>' for stars in range(5, 0, -1)) + '</ul>'
        else:
            rating_summary += '<p>No website ratings yet.</p>'
        rating_summary += '</div>'
        with connect() as db:
            metrics = db.execute("""SELECT COALESCE(SUM(page_views), 0),
                COALESCE(SUM(not_found), 0), COALESCE(SUM(server_errors), 0)
                FROM website_daily_metrics WHERE day >= date('now', '-6 days')""").fetchone()
        metrics_summary = ('<div class="dashboard-box"><h2>Website activity</h2>'
            '<p>Last 7 days (UTC): ' + str(metrics[0]) + ' public page views · ' +
            str(metrics[1]) + ' page or asset not found · ' + str(metrics[2]) +
            ' server errors.</p><p>These are request counts, not unique visitors; '
            'bots and repeat visits may be included.</p></div>')
        public_search = public_search.strip()[:100]
        escaped_search = public_search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        search_pattern = '%' + escaped_search + '%'
        where = "WHERE reference LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\' OR message LIKE ? ESCAPE '\\'"
        args = (search_pattern,) * 5
        if public_type not in {'general', 'distribution', 'bulk'}:
            public_type = ''
        if public_type:
            where = 'WHERE (' + where.removeprefix('WHERE ') + ') AND enquiry_type=?'
            args += (public_type,)
        per_page = 20
        with connect() as db:
            total = db.execute('SELECT COUNT(*) FROM public_enquiries ' + where, args).fetchone()[0]
            total_pages = max(1, (total + per_page - 1) // per_page)
            public_page = max(1, min(public_page, total_pages))
            public_rows = db.execute('SELECT * FROM public_enquiries ' + where +
                ' ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
                (*args, per_page, (public_page - 1) * per_page)).fetchall()
        public_items = []
        for row in public_rows:
            day = datetime.fromtimestamp(row['created_at'], timezone.utc).strftime('%d %b %Y')
            company = ' · ' + field(row['company']) if row['company'] else ''
            target = 'completed' if row['status'] == 'new' else 'new'
            label = 'Mark completed' if target == 'completed' else 'Reopen'
            alert_label = {'sent': 'Email alert sent', 'failed': 'Email alert failed',
                           'pending': 'Email alert pending', 'not_configured': 'Email alerts not configured'}.get(row['notification_status'], 'Email alert status unknown')
            type_label = {'general': 'General enquiry', 'distribution': 'Distribution enquiry', 'bulk': 'Bulk supply enquiry'}.get(row['enquiry_type'], 'Website enquiry')
            public_items.append('<article class="dashboard-item"><h3>' + field(row['reference']) + '</h3>'
                '<div class="dashboard-meta"><span>' + field(row['name']) + ' · ' + field(row['email']) + company + '</span>'
                '<span>' + field(type_label) + '</span><span>' + day + ' UTC</span><span class="dashboard-status">' + field(row['status']) + '</span>'
                '<span>' + field(alert_label) + '</span></div><p>' + field(row['message']) + '</p>'
                '<form method="post" action="/dashboard/public-enquiries/' + str(row['id']) + '/status">'
                '<input type="hidden" name="csrf" value="' + csrf + '">'
                '<input type="hidden" name="status" value="' + target + '">'
                '<button class="button button-secondary" type="submit">' + label + '</button></form></article>')
        type_options = ''.join('<option value="' + value + '"' + (' selected' if public_type == value else '') + '>' + label + '</option>' for value, label in [('', 'All enquiry types'), ('distribution', 'Distribution enquiries'), ('bulk', 'Bulk supply enquiries'), ('general', 'General enquiries')])
        search_form = ('<form class="dashboard-search" action="/dashboard#website-enquiries" method="get">'
            '<label for="public-search">Search website enquiries</label> '
            '<input id="public-search" type="search" name="q" maxlength="100" value="' + field(public_search) + '"> '
            '<label for="public-type">Enquiry type</label> <select id="public-type" name="type">' + type_options + '</select> '
            '<button class="button button-secondary" type="submit">Search</button></form>')
        page_links = []
        for label, number in [('Previous', public_page - 1), ('Next', public_page + 1)]:
            if 1 <= number <= total_pages:
                query = urlencode({'q': public_search, 'type': public_type, 'page': number})
                page_links.append('<a href="/dashboard?' + field(query) + '#website-enquiries">' + label + '</a>')
        pagination = '<nav class="dashboard-pagination" aria-label="Website enquiry pages">' + ' '.join(page_links) + ' <span>Page ' + str(public_page) + ' of ' + str(total_pages) + '</span></nav>'
        public_listing = '<h2 class="dashboard-list-title" id="website-enquiries">Website enquiries</h2>' + search_form + (
            '<div class="dashboard-list">' + ''.join(public_items) + '</div>' if public_items
            else '<div class="dashboard-empty">No website enquiries found.</div>') + pagination
    return head + form + rating_summary + metrics_summary + heading + listing + public_listing + '</div></section>'


@asynccontextmanager
async def lifespan(_app):
    init_db()
    worker = None
    if os.environ.get('ELARIS_AUTO_BACKUP', '1').strip().lower() not in ('0', 'false', 'no'):
        worker = start_backup_worker(DATA_DIR)
    try:
        yield
    finally:
        if worker:
            stop, thread = worker
            stop.set()
            await run_in_threadpool(thread.join, 30)


app = FastAPI(title="ELARIS", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
allowed_hosts = ['localhost', '127.0.0.1']
if public_base_url():
    allowed_hosts.append(urlsplit(public_base_url()).hostname)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
app.mount("/assets", StaticFiles(directory=ROOT / "assets"), name="assets")

PUBLIC_METRICS_PAGES = frozenset({
    '/', '/water', '/water/200ml', '/water/500ml', '/water/1l', '/quality',
    '/company', '/owner', '/business', '/industries', '/partner',
    '/bulk-supply', '/contact', '/faq', '/privacy', '/terms',
})


def record_website_metric(metric: str) -> None:
    """Count only event type and UTC day; never persist request identifiers."""
    if metric not in {'page_views', 'not_found', 'server_errors'}:
        return
    try:
        with closing(sqlite3.connect(DB_PATH.resolve().as_uri() + '?mode=rw', uri=True, timeout=0.1)) as db:
            db.execute(
                "INSERT INTO website_daily_metrics(day, " + metric + ") VALUES(date('now'), 1) "
                "ON CONFLICT(day) DO UPDATE SET " + metric + "=" + metric + "+1"
            )
            db.commit()
    except (OSError, sqlite3.Error):
        # A short timeout bounds impact; analytics must not break the page.
        logger.warning("Unable to record a website activity count.")


async def count_website_metric(metric: str) -> None:
    try:
        await run_in_threadpool(record_website_metric, metric)
    except Exception:
        # Do not leak request details, and keep the original response intact.
        logger.warning("Unable to record a website activity count.")


@app.middleware("http")
async def security_headers(request, call_next):
    try:
        response = await call_next(request)
    except Exception:
        await count_website_metric('server_errors')
        raise
    if response.status_code >= 500:
        await count_website_metric('server_errors')
    elif response.status_code == 404:
        await count_website_metric('not_found')
    elif request.method == 'GET' and response.status_code == 200 and request.url.path in PUBLIC_METRICS_PAGES:
        await count_website_metric('page_views')
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    # no-referrer makes browsers send Origin: null for form submissions,
    # which correctly fails the CSRF origin check. Same-origin still withholds
    # referrers from other sites while allowing our forms to send their origin.
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.scheme == 'https':
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
        "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "public, max-age=3600"
    else:
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(404)
async def not_found(request: Request, _exc):
    if request.url.path.startswith('/assets/'):
        return PlainTextResponse('Not found.', status_code=404)
    return HTMLResponse('<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex, nofollow"><title>Page not found | ELARIS</title>'
        f'<link rel="stylesheet" href="{SITE_STYLESHEET}"></head><body><main id="main">'
        '<section class="page-intro"><div class="container"><h1>Page not found.</h1>'
        '<p>The page you requested is unavailable.</p><a class="button button-primary" href="/">Return home</a>'
        '</div></section></main>' + (TEMPLATES / 'partials' / 'footer.html').read_text(encoding='utf-8').replace('{{rating_csrf}}', '').replace('{{rating_state}}', 'guest') +
        '</body></html>', status_code=404)


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return HTMLResponse(render("home", current_session(request)))


@app.get("/water", response_class=HTMLResponse)
def water_page(request: Request):
    return HTMLResponse(render("water", current_session(request)))


@app.get('/water/{slug}', response_class=HTMLResponse)
def water_product_page(request: Request, slug: str):
    product = WATER_PRODUCTS.get(slug)
    if not product:
        raise HTTPException(status_code=404)
    size = product['size']
    return HTMLResponse(render('water_product', current_session(request),
        seo_title=f'{size} Packaged Drinking Water | ELARIS',
        seo_description=f'Explore ELARIS {size} packaged drinking water, available in a case of {product["case"]}. Enquire about pricing and availability.',
        seo_path='/water/' + slug, product_size=field(size), product_case=field(product['case']),
        product_image=field(product['image']), product_intro=field(product['intro']),
        product_enquiry=field('/contact?' + urlencode({'product': size}))))


@app.get('/website-rating/token', include_in_schema=False)
def website_rating_token(request: Request):
    session = current_session(request)
    if session and session.get('role') == 'admin':
        return PlainTextResponse('Ratings are for website visitors.', status_code=403)
    response = Response(status_code=204, headers={'Cache-Control': 'no-store'})
    response.headers['X-ELARIS-CSRF'] = session['csrf'] if session else new_session(response)
    return response


@app.post('/website-rating')
async def submit_website_rating(request: Request):
    session = current_session(request)
    if session and session.get('role') == 'admin':
        return PlainTextResponse('Ratings are for website visitors.', status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form data.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the page and try again.', status_code=403)
    stars = values.get('rating', '')
    if stars not in ('1', '2', '3', '4', '5'):
        return PlainTextResponse('Choose a rating from 1 to 5 stars.', status_code=400)
    now = int(time.time())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if signed_in(session):
            db.execute('''INSERT INTO website_ratings(user_id, rating, updated_at)
                VALUES(?,?,?) ON CONFLICT(user_id)
                DO UPDATE SET rating=excluded.rating, updated_at=excluded.updated_at''',
                (session['user_id'], int(stars), now))
        else:
            # Limit new anonymous ratings from one client without requiring
            # visitors to sign in. Existing sessions can still revise a rating.
            existing = db.execute('SELECT 1 FROM website_ratings_guest WHERE session_hash=?', (session['token_hash'],)).fetchone()
            if not existing:
                ip_hash = hashlib.sha256((request.client.host if request.client else 'local').encode('utf-8')).hexdigest()
                db.execute('DELETE FROM website_rating_rate_events WHERE created_at<?', (now - 3600,))
                count = db.execute('SELECT COUNT(*) FROM website_rating_rate_events WHERE ip_hash=? AND created_at>?', (ip_hash, now - 3600)).fetchone()[0]
                if count >= 20:
                    return PlainTextResponse('Too many ratings from this connection. Please try again later.', status_code=429, headers={'Retry-After': '3600'})
                db.execute('INSERT INTO website_rating_rate_events(ip_hash,created_at) VALUES(?,?)', (ip_hash, now))
            db.execute('''INSERT INTO website_ratings_guest(session_hash, rating, updated_at)
                VALUES(?,?,?) ON CONFLICT(session_hash)
                DO UPDATE SET rating=excluded.rating, updated_at=excluded.updated_at''',
                (session['token_hash'], int(stars), now))
    return RedirectResponse('/#rating-thanks', status_code=303)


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
    product = request.query_params.get('product', '')
    message = ('I would like to enquire about ' + product + ' water. Please provide bulk availability and packaging information.') if product in {'200 ml', '500 ml', '1 litre'} else ''
    return contact_response(request, values={'message': message})


def contact_response(request: Request, message='', values=None, status=200, success=False):
    values = values or {}
    session = current_session(request)
    if not signed_in(session):
        return HTMLResponse(render('contact', session, enquiry_next=contact_enquiry_path(request.query_params.get('product', ''))))
    response = HTMLResponse('', status_code=status)
    csrf = session['csrf']
    response.body = render('contact', session, csrf=field(csrf),
        submission_id=field(values.get('submission_id') or secrets.token_urlsafe(24)),
        form_notice=('<p class="form-note" role="status">' + field(message) + '</p>') if success else notice(message),
        contact_name=field(values.get('name', '')), contact_email=field(values.get('email', '')),
        contact_company=field(values.get('company', '')), contact_message=field(values.get('message', ''))).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


@app.get('/account/enquiry-access', include_in_schema=False)
def enquiry_access(request: Request):
    return Response(status_code=204 if signed_in(current_session(request)) else 401)


@app.get('/whatsapp-enquiry', include_in_schema=False)
def whatsapp_enquiry():
    return RedirectResponse('/login', status_code=303)


@app.get("/quality", response_class=HTMLResponse)
def quality_page(request: Request):
    return HTMLResponse(render("quality", current_session(request)))


@app.get("/dealership", response_class=RedirectResponse, status_code=301)
def dealership_page():
    return RedirectResponse("/#distribution", status_code=301)


@app.get('/industries', response_class=HTMLResponse)
def industries_page(request: Request):
    return HTMLResponse(render('industries', current_session(request)))


def business_form_response(request, kind, values=None, message='', status=200, success=False):
    values = values or {}
    session = current_session(request)
    if not signed_in(session):
        return HTMLResponse(render('partner' if kind == 'distribution' else 'bulk_supply', session))
    response = HTMLResponse('', status_code=status)
    csrf = session['csrf']
    controls = []
    for key, label, kind_of_field, required, limit, choices in BUSINESS_FORM_FIELDS[kind]:
        value = values.get(key, '')
        attrs = ' id="business-' + key + '" name="' + key + '"' + (' required' if required else '')
        if key == 'pin':
            attrs += ' inputmode="numeric" autocomplete="postal-code" pattern="[0-9]{6}"'
        elif key == 'phone':
            attrs += ' inputmode="tel" autocomplete="tel"'
        if kind_of_field == 'select':
            options = '<option value="">Select an option</option>' + ''.join(
                '<option value="' + field(option) + '"' + (' selected' if option == value else '') + '>' + field(option) + '</option>' for option in choices)
            control = '<select' + attrs + '>' + options + '</select>'
        elif kind_of_field == 'textarea':
            control = '<textarea' + attrs + ' maxlength="' + str(limit) + '" rows="3">' + field(value) + '</textarea>'
        else:
            control = '<input type="' + kind_of_field + '"' + attrs + ' maxlength="' + str(limit) + '" value="' + field(value) + '">'
        controls.append('<label' + (' class="field-wide"' if kind_of_field == 'textarea' else '') + ' for="business-' + key + '">' + field(label) + ('' if required else ' <span>(optional)</span>') + control + '</label>')
    response.body = render('partner' if kind == 'distribution' else 'bulk_supply', session,
        csrf=field(csrf), submission_id=field(values.get('submission_id') or secrets.token_urlsafe(24)),
        business_fields=''.join(controls),
        form_notice=('<p class="form-success" role="status">' + field(message) + '</p>') if success else notice(message)).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


@app.get('/partner', response_class=HTMLResponse)
def partner_page(request: Request):
    return business_form_response(request, 'distribution')


@app.get('/bulk-supply', response_class=HTMLResponse)
def bulk_supply_page(request: Request):
    return business_form_response(request, 'bulk')


async def submit_business_form(request, kind):
    session = current_session(request)
    if not signed_in(session):
        return PlainTextResponse('Sign in to submit an enquiry.', status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form data.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the page and try again.', status_code=403)
    submission_id = values.get('submission_id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', submission_id) or values.get('website', ''):
        return business_form_response(request, kind, values, 'Please check the form and try again.', 400)
    clean = {}
    try:
        for key, label, field_type, required, limit, choices in BUSINESS_FORM_FIELDS[kind]:
            value = values.get(key, '').strip()
            if (required and not value) or len(value) > limit:
                raise ValueError('Please check ' + label.lower() + ' (maximum ' + str(limit) + ' characters).')
            if value and field_type == 'select' and value not in choices:
                raise ValueError('Please select a valid ' + label.lower() + '.')
            if value and field_type == 'date':
                try:
                    datetime.strptime(value, '%Y-%m-%d')
                except ValueError:
                    raise ValueError('Please enter a valid start date.')
            clean[key] = value
        clean['name'] = validate_name(clean['name'])
        clean['email'] = normalise_email(clean['email'])
        if not re.fullmatch(r'[0-9+() .-]{7,25}', clean['phone']) or sum(ch.isdigit() for ch in clean['phone']) < 7:
            raise ValueError('Please enter a valid mobile number.')
        if not re.fullmatch(r'[0-9]{6}', clean['pin']):
            raise ValueError('Please enter a 6-digit PIN code.')
        message = '\n'.join(label + ': ' + clean[key] for key, label, *_ in BUSINESS_FORM_FIELDS[kind] if clean[key])
        if len(message) > 4000:
            raise ValueError('Please shorten the details to a total of 4,000 characters.')
    except ValueError as exc:
        return business_form_response(request, kind, values, str(exc), 400)
    address = request.client.host if request.client else 'local'
    try:
        outcome, reference = store_public_enquiry(hashlib.sha256(submission_id.encode('ascii')).hexdigest(),
            session['token_hash'], hashlib.sha256(address.encode('utf-8')).hexdigest(),
            clean['name'], clean['email'], clean['company'], message, int(time.time()), kind)
    except sqlite3.Error:
        return PlainTextResponse('Your enquiry could not be recorded. Please try again or contact ELARIS directly.', status_code=503)
    if outcome == 'conflict':
        return PlainTextResponse('This form has already been used. Reload the page.', status_code=409)
    if outcome == 'changed':
        values = {**values, 'submission_id': secrets.token_urlsafe(24)}
        return business_form_response(request, kind, values,
            'Your earlier enquiry was already recorded. Please submit these updated details again.', 409)
    if outcome == 'limited':
        return business_form_response(request, kind, values, 'Too many enquiries. Please wait and try again.', 429)
    if outcome == 'created':
        await run_in_threadpool(notify_public_enquiry, reference)
    return business_form_response(request, kind, message='Your enquiry has been recorded. Your reference is ' + reference + '.', success=True)


@app.post('/partner')
async def partner_submit(request: Request):
    return await submit_business_form(request, 'distribution')


@app.post('/bulk-supply')
async def bulk_supply_submit(request: Request):
    return await submit_business_form(request, 'bulk')


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return HTMLResponse(render("privacy", current_session(request)))


@app.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return HTMLResponse(render("terms", current_session(request)))


@app.post("/contact")
async def contact_submit(request: Request):
    session = current_session(request)
    if not signed_in(session):
        return PlainTextResponse('Sign in to submit an enquiry.', status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form data.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the page and try again.', status_code=403)
    submission_id = values.get('submission_id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', submission_id) or values.get('website', ''):
        return contact_response(request, 'Please check the form and try again.', values, 400)
    try:
        name = validate_name(values.get('name', ''))
        email = normalise_email(values.get('email', ''))
        company, message = values.get('company', '').strip(), values.get('message', '').strip()
        if len(company) > 100 or not 1 <= len(message) <= 4000:
            raise ValueError('Enter a message of up to 4,000 characters and a business name of up to 100 characters.')
    except ValueError as exc:
        return contact_response(request, str(exc), values, 400)
    now = int(time.time())
    submission_hash = hashlib.sha256(submission_id.encode('ascii')).hexdigest()
    address = request.client.host if request.client else 'local'
    ip_hash = hashlib.sha256(address.encode('utf-8')).hexdigest()
    try:
        outcome, reference = store_public_enquiry(submission_hash, session['token_hash'], ip_hash,
            name, email, company, message, now)
    except sqlite3.Error:
        return PlainTextResponse('Your enquiry could not be recorded. Please try again or contact ELARIS directly.', status_code=503)
    if outcome == 'conflict':
        return PlainTextResponse('This form has already been used. Reload the page.', status_code=409)
    if outcome == 'changed':
        values = {**values, 'submission_id': secrets.token_urlsafe(24)}
        return contact_response(request,
            'Your earlier enquiry was already recorded. Please submit these updated details again.', values, 409)
    if outcome == 'limited':
        return contact_response(request, 'Too many enquiries. Please wait and try again.', values, 429)
    if outcome == 'created':
        await run_in_threadpool(notify_public_enquiry, reference)
    return contact_response(request, 'Your enquiry has been recorded. Your reference is ' + reference + '.', success=True)


def store_public_enquiry(submission_hash, session_hash, ip_hash, name, email, company, message, now, enquiry_type='general'):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT reference, session_hash, enquiry_type, name, email, company, message FROM public_enquiries WHERE submission_hash=?', (submission_hash,)).fetchone()
        if existing:
            if existing['enquiry_type'] != enquiry_type or not hmac.compare_digest(existing['session_hash'], session_hash):
                return 'conflict', ''
            if (existing['name'], existing['email'], existing['company'], existing['message']) != (name, email, company, message):
                return 'changed', existing['reference']
            return 'saved', existing['reference']
        db.execute('DELETE FROM public_enquiry_rate_events WHERE created_at<?', (now - 3600,))
        count = db.execute('SELECT COUNT(*) FROM public_enquiry_rate_events WHERE ip_hash=? AND created_at>?', (ip_hash, now - 3600)).fetchone()[0]
        if count >= 5:
            return 'limited', ''
        reference = 'EL-' + secrets.token_hex(6).upper()
        db.execute('INSERT INTO public_enquiries(reference,submission_hash,session_hash,name,email,company,message,created_at,enquiry_type) VALUES(?,?,?,?,?,?,?,?,?)',
            (reference, submission_hash, session_hash, name, email, company, message, now, enquiry_type))
        db.execute('INSERT INTO public_enquiry_rate_events(ip_hash,created_at) VALUES(?,?)', (ip_hash, now))
        return 'created', reference


def notify_public_enquiry(reference):
    """Optionally email the recorded enquiry to the configured business address."""
    keys = ('ELARIS_NOTIFY_SMTP_HOST', 'ELARIS_NOTIFY_SMTP_USER', 'ELARIS_NOTIFY_SMTP_PASSWORD',
            'ELARIS_NOTIFY_FROM', 'ELARIS_NOTIFY_TO')
    config = {key: os.environ.get(key, '').strip() for key in keys}
    if not all(config.values()):
        return
    status = 'failed'
    try:
        with connect() as db:
            enquiry = db.execute('SELECT name,email,company,message,enquiry_type FROM public_enquiries WHERE reference=?', (reference,)).fetchone()
        if not enquiry:
            raise ValueError('Enquiry not found')
        sender = normalise_email(config['ELARIS_NOTIFY_FROM'])
        recipient = normalise_email(config['ELARIS_NOTIFY_TO'])
        port = int(os.environ.get('ELARIS_NOTIFY_SMTP_PORT', '587'))
        if port < 1 or port > 65535:
            raise ValueError('Invalid SMTP port')
        message = EmailMessage()
        message['From'] = sender
        message['To'] = recipient
        message['Subject'] = 'New ELARIS website enquiry: ' + reference
        message['Reply-To'] = normalise_email(enquiry['email'])
        kind = {'general': 'General enquiry', 'distribution': 'Distribution enquiry', 'bulk': 'Bulk supply enquiry'}.get(enquiry['enquiry_type'], 'Website enquiry')
        message.set_content('Reference: ' + reference + '\nType: ' + kind + '\nName: ' + enquiry['name'] +
            '\nEmail: ' + enquiry['email'] + '\nCompany: ' + enquiry['company'] + '\n\nDetails:\n' + enquiry['message'])
        context = ssl.create_default_context()
        if port == 465:
            smtp = smtplib.SMTP_SSL(config['ELARIS_NOTIFY_SMTP_HOST'], port, timeout=10, context=context)
        else:
            smtp = smtplib.SMTP(config['ELARIS_NOTIFY_SMTP_HOST'], port, timeout=10)
        with smtp:
            if port != 465:
                smtp.starttls(context=context)
            smtp.login(config['ELARIS_NOTIFY_SMTP_USER'], config['ELARIS_NOTIFY_SMTP_PASSWORD'])
            smtp.send_message(message)
        status = 'sent'
    except (OSError, ValueError, sqlite3.Error, smtplib.SMTPException):
        logger.warning('Website enquiry email alert failed; check notification configuration and SMTP server.')
    try:
        with connect() as db:
            db.execute('UPDATE public_enquiries SET notification_status=? WHERE reference=?', (status, reference))
    except sqlite3.Error:
        logger.warning('Could not record website enquiry email alert status.')


@app.get('/favicon.ico', include_in_schema=False)
def favicon():
    return FileResponse(ROOT / 'assets' / 'elaris-logo.webp', media_type='image/webp', headers={'Cache-Control': 'public, max-age=3600'})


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
    urls = ["/", "/water", *('/water/' + slug for slug in WATER_PRODUCTS), "/quality", "/company", "/owner", "/business", "/industries", "/partner", "/bulk-supply", "/contact", "/faq", "/privacy", "/terms"]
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
    return otp_request_response(request, channel, 'login', next_path=safe_enquiry_next(request.query_params.get('next', '')))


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
    next_path = safe_enquiry_next(values.get('next', '')) if purpose == 'login' else ''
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
        return otp_request_response(request, channel, purpose, str(exc), raw_destination, raw_name, 400, next_path=next_path)
    try:
        provider = otp_provider(channel)
    except OTPUnavailable:
        return otp_request_response(request, channel, purpose, 'Email codes are not available yet. Please contact ELARIS for assistance.', raw_destination, raw_name, 503, next_path=next_path)
    address = request.client.host if request.client else 'local'
    if not otp_rate_allowed(address, channel, destination):
        return otp_request_response(request, channel, purpose, 'Too many code requests. Please wait and try again.', raw_destination, raw_name, 429, next_path=next_path)
    try:
        verification_sid = await run_in_threadpool(provider.start, destination, channel)
    except (OTPUnavailable, OTPRejected):
        return otp_request_response(request, channel, purpose, 'We could not send a code. Please try again later.', raw_destination, raw_name, 503, next_path=next_path)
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
    return otp_check_response(request, {'id': challenge_id, 'channel': channel, 'purpose': purpose, 'destination': destination}, next_path=next_path)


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
    next_path = safe_enquiry_next(values.get('next', ''))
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
        with connect() as db:
            admin = db.execute("SELECT id FROM users WHERE email=? AND role='admin'", (challenge['destination'],)).fetchone() if public_base_url() and challenge['purpose'] == 'login' else None
        mfa_started = bool(admin and admin_mfa_enabled() and isinstance(provider, SupabaseEmailOTP))
        if mfa_started:
            try:
                approved = await run_in_threadpool(admin_mfa.begin, session['token_hash'], admin['id'],
                                                   challenge['destination'], code, provider.url, provider.key)
            except MFAError:
                approved = False
        else:
            approved = await run_in_threadpool(provider.check, challenge['verification_sid'], code, challenge['destination'], challenge['channel'])
    except OTPRejected:
        approved = False
    except OTPUnavailable:
        with connect() as db:
            # A provider outage is not an incorrect code. Restore the reserved
            # attempt so customers can retry without losing their remaining tries.
            db.execute("UPDATE otp_challenges SET state='pending', attempts=MAX(attempts-1, 0) WHERE id=? AND state='checking'", (challenge_id,))
        return otp_check_response(request, challenge, 'We could not check the code. Please try again.', 503, next_path=next_path)
    if not approved:
        with connect() as db:
            db.execute("UPDATE otp_challenges SET state=CASE WHEN attempts>=5 THEN 'failed' ELSE 'pending' END WHERE id=? AND state='checking'", (challenge_id,))
        return otp_check_response(request, challenge, 'That code is incorrect or expired. Please try again.', 400, next_path=next_path)

    result_error = ''
    set_password = False
    user_id = None
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current = db.execute("""SELECT c.* FROM otp_challenges c JOIN sessions s ON s.token_hash=c.session_hash
            WHERE c.id=? AND c.session_hash=? AND c.state='checking' AND c.expires_at>? AND s.expires_at>?""",
            (challenge_id, session['token_hash'], int(time.time()), int(time.time()))).fetchone()
        if not current:
            admin_mfa.discard(session['token_hash'])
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
        elif existing and existing['role'] == 'admin' and public_base_url():
            if mfa_started and existing['id'] == admin['id']:
                return RedirectResponse('/auth/admin/mfa', status_code=303)
            result_error = 'Admin sign-in is unavailable until multi-factor authentication is configured.'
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
    response = RedirectResponse(next_path or '/dashboard', status_code=303)
    new_session(response, user_id)
    return response


def admin_mfa_page(session, message='', status=200):
    return HTMLResponse(render('admin_mfa', session, csrf=field(session['csrf']), error=notice(message)), status_code=status)


@app.get('/auth/admin/mfa', response_class=HTMLResponse)
def admin_mfa_form(request: Request):
    session = current_session(request)
    if not admin_mfa_enabled() or not public_base_url() or not session or session.get('user_id') or not admin_mfa.exists(session['token_hash']):
        return RedirectResponse('/login', status_code=303)
    return admin_mfa_page(session)


@app.post('/auth/admin/mfa')
async def admin_mfa_submit(request: Request):
    session = current_session(request)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form.', status_code=400)
    if not admin_mfa_enabled() or not public_base_url() or not session or session.get('user_id') or not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Start again.', status_code=403)
    code = values.get('code', '').strip()
    if not re.fullmatch(r'[0-9]{6}', code):
        return admin_mfa_page(session, 'Enter the six-digit code from your authenticator.', 400)
    try:
        provider = otp_provider('email')
        if not isinstance(provider, SupabaseEmailOTP):
            raise MFAError('Provider unavailable')
        user_id, verified_email = await run_in_threadpool(admin_mfa.verify, session['token_hash'], code, provider.url)
    except (MFAError, OTPUnavailable):
        if not admin_mfa.exists(session['token_hash']):
            return PlainTextResponse('Verification expired. Please sign in again.', status_code=400)
        return admin_mfa_page(session, 'That code could not be verified. Please try again.', 400)
    with connect() as db:
        admin = db.execute("SELECT id FROM users WHERE id=? AND email=? AND role='admin'", (user_id, verified_email)).fetchone()
    if not admin:
        return PlainTextResponse('Sign-in is unavailable. Please start again.', status_code=403)
    delete_session(session)
    response = RedirectResponse('/dashboard', status_code=303)
    new_session(response, user_id, admin_mfa_verified=True)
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
    try:
        page = int(request.query_params.get('page', '1'))
    except ValueError:
        page = 1
    search = request.query_params.get('q', '')
    return HTMLResponse(render("dashboard", session, dashboard_content=dashboard_content(session, page, search, request.query_params.get('type', ''))))


@app.post('/account/delete')
async def delete_account(request: Request):
    session = current_session(request)
    if not session or session.get('role') != 'customer':
        return PlainTextResponse('Customer sign-in required.', status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the dashboard and try again.', status_code=403)
    if values.get('confirmation', '').strip() != 'DELETE':
        return PlainTextResponse('Type DELETE to confirm account deletion.', status_code=400)
    with connect() as db:
        result = db.execute("DELETE FROM users WHERE id=? AND role='customer'", (session['user_id'],))
        if not result.rowcount:
            return PlainTextResponse('Account not found.', status_code=404)
    response = RedirectResponse('/login?deleted=1', status_code=303)
    response.delete_cookie(COOKIE_NAME, path='/', samesite='strict', httponly=True)
    return response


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
    submission_id = values.get('submission_id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', submission_id):
        return PlainTextResponse('This form has expired. Reload the dashboard and try again.', status_code=400)
    submission_hash = hashlib.sha256(submission_id.encode('ascii')).hexdigest()
    now = int(time.time())
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT s.customer_id,e.subject,e.message FROM account_enquiry_submissions s JOIN enquiries e ON e.id=s.enquiry_id WHERE s.submission_hash=?', (submission_hash,)).fetchone()
        if existing:
            if existing['customer_id'] != session['user_id']:
                return PlainTextResponse('This form has already been used. Reload the dashboard.', status_code=409)
            if (existing['subject'], existing['message']) != (subject, message):
                content = dashboard_content(session, account_values={'subject': subject, 'message': message},
                    account_error='Your earlier enquiry was already recorded. Please submit these updated details again.')
                return HTMLResponse(render('dashboard', session, dashboard_content=content), status_code=409)
            return RedirectResponse('/dashboard', status_code=303)
        count = db.execute('SELECT COUNT(*) FROM enquiries WHERE customer_id=? AND created_at>?', (session['user_id'], now - 3600)).fetchone()[0]
        if count >= 5:
            return PlainTextResponse('Too many enquiries. Please wait before trying again.', status_code=429)
        result = db.execute(
            "INSERT INTO enquiries(customer_id,subject,message,status,created_at) VALUES(?,?,?,'new',?)",
            (session["user_id"], subject, message, now),
        )
        db.execute('INSERT INTO account_enquiry_submissions(submission_hash,customer_id,enquiry_id) VALUES(?,?,?)',
                   (submission_hash, session['user_id'], result.lastrowid))
    return RedirectResponse("/dashboard", status_code=303)


@app.post('/dashboard/public-enquiries/{enquiry_id}/status')
async def update_public_enquiry(request: Request, enquiry_id: int):
    session = current_session(request)
    if not session or session.get('role') != 'admin':
        return PlainTextResponse('Admin sign-in required.', status_code=403)
    try:
        values = await form_values(request)
    except ValueError:
        return PlainTextResponse('Invalid form.', status_code=400)
    if not csrf_valid(request, session, values):
        return PlainTextResponse('The form expired. Reload the dashboard and try again.', status_code=403)
    status = values.get('status', '')
    if status not in {'new', 'completed'}:
        return PlainTextResponse('Invalid status.', status_code=400)
    with connect() as db:
        result = db.execute('UPDATE public_enquiries SET status=? WHERE id=?', (status, enquiry_id))
        if result.rowcount == 0:
            return PlainTextResponse('Enquiry not found.', status_code=404)
    return RedirectResponse('/dashboard#website-enquiries', status_code=303)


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
