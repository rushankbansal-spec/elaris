import sqlite3
from app import connect, init_db, normalise_email, validate_name

init_db()
print('Create the first ELARIS admin account. Sign-in uses an email code; no password is needed.')
try:
    name = validate_name(input('Admin name: '))
    email = normalise_email(input('Admin email address: '))
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute("SELECT 1 FROM users WHERE role='admin' LIMIT 1").fetchone():
            raise ValueError('An admin account already exists. No changes were made.')
        db.execute("INSERT INTO users(name,email,role,created_at) VALUES(?,?,'admin',strftime('%s','now'))", (name, email))
except (ValueError, sqlite3.IntegrityError) as exc:
    print('Could not create the admin account:', exc)
    raise SystemExit(1)
print('Admin account created. Configure email verification, then sign in at /login using this email.')
