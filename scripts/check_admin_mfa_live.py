"""Test the admin MFA flow against the configured provider in a temporary DB.

This sends a sign-in email to the local administrator who runs the command.
The email and authenticator codes are entered privately and are never logged.
"""
import getpass
import os
import re
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient
import app as site


def hidden(response, name):
    match = re.search(r'name="' + re.escape(name) + r'" value="([^"]+)"', response.text)
    if not match:
        raise RuntimeError('The sign-in form did not load as expected.')
    return match.group(1)


def main():
    email = site.normalise_email(input('Enrolled administrator email: '))
    if not site.DB_PATH.exists():
        raise RuntimeError('The local administrator database was not found.')
    with closing(sqlite3.connect(site.DB_PATH.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        if not db.execute("SELECT 1 FROM users WHERE email=? AND role='admin'", (email,)).fetchone():
            raise RuntimeError('That email is not an administrator in the local database.')
    with tempfile.TemporaryDirectory(prefix='elaris-mfa-check-') as temp:
        site.DATA_DIR, site.DB_PATH = Path(temp), Path(temp) / 'test.sqlite3'
        os.environ['ELARIS_PUBLIC_URL'] = 'https://localhost'
        os.environ['ELARIS_ENABLE_ADMIN_MFA'] = '1'
        os.environ['ELARIS_AUTO_BACKUP'] = '0'
        with TestClient(site.app, base_url='https://localhost') as client:
            with site.connect() as db:
                db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Administrator',?,'admin',0)", (email,))
            page = client.get('/login')
            sent = client.post('/auth/otp/start', data={'csrf': hidden(page, 'csrf'), 'channel': 'email',
                'purpose': 'login', 'destination': email}, follow_redirects=False)
            if sent.status_code != 200 or 'challenge_id' not in sent.text:
                raise RuntimeError('Could not request the email code. Check Supabase and Brevo.')
            email_code = getpass.getpass('Enter the new email code (input is hidden): ').strip()
            first = client.post('/auth/otp/check', data={'csrf': hidden(sent, 'csrf'),
                'challenge_id': hidden(sent, 'challenge_id'), 'code': email_code}, follow_redirects=False)
            if first.status_code != 303 or first.headers.get('location') != '/auth/admin/mfa':
                raise RuntimeError('Email verification or authenticator enrollment was not accepted.')
            if client.get('/dashboard', follow_redirects=False).status_code != 303:
                raise RuntimeError('The dashboard did not require the second factor.')
            page = client.get('/auth/admin/mfa')
            auth_code = getpass.getpass('Enter the current authenticator code (input is hidden): ').strip()
            result = client.post('/auth/admin/mfa', data={'csrf': hidden(page, 'csrf'), 'code': auth_code}, follow_redirects=False)
            if result.status_code != 303 or result.headers.get('location') != '/dashboard':
                raise RuntimeError('Authenticator verification did not succeed.')
            dashboard = client.get('/dashboard')
            if 'ADMIN DASHBOARD' not in dashboard.text:
                raise RuntimeError('The administrator dashboard did not open.')
            logout = client.post('/logout', data={'csrf': hidden(dashboard, 'csrf')}, follow_redirects=False)
            if logout.status_code != 303 or client.get('/dashboard', follow_redirects=False).status_code != 303:
                raise RuntimeError('Logout verification failed.')
        print('Live provider check passed: both factors, admin dashboard and logout.')
        print('This checks the local app, not a hosted deployment.')


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        if isinstance(exc, RuntimeError):
            print(str(exc), file=sys.stderr)
        else:
            print('The live check was not completed. Please try again.', file=sys.stderr)
        sys.exit(1)
