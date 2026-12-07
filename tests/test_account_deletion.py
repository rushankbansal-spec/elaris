import tempfile
import unittest
import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import app as site


class AccountDeletionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir, self.old_path = site.DATA_DIR, site.DB_PATH
        site.DATA_DIR = Path(self.tmp.name)
        site.DB_PATH = site.DATA_DIR / 'test.sqlite3'
        self.client = TestClient(site.app, base_url='http://localhost')
        self.client.__enter__()
        with site.connect() as db:
            self.user_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Buyer','buyer@example.com',1,'customer',0)"
            ).lastrowid
            self.other_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Other','other@example.com',1,'customer',0)"
            ).lastrowid
            self.admin_id = db.execute(
                "INSERT INTO users(name,email,email_verified,role,created_at) VALUES('Admin','admin@example.com',1,'admin',0)"
            ).lastrowid
            db.execute("INSERT INTO enquiries(customer_id,subject,message,status,created_at) VALUES(?, 'Order', 'Details', 'new', 0)", (self.user_id,))
            db.execute('INSERT INTO website_ratings(user_id,rating,updated_at) VALUES(?,5,0)', (self.user_id,))
        self.sign_in(self.user_id)

    def tearDown(self):
        self.client.__exit__(None, None, None)
        site.DATA_DIR, site.DB_PATH = self.old_dir, self.old_path
        self.tmp.cleanup()

    def sign_in(self, user_id):
        response = site.Response()
        csrf = site.new_session(response, user_id)
        cookie = response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1]
        self.client.cookies.set(site.COOKIE_NAME, cookie)
        return csrf

    def test_confirmation_and_csrf_are_required(self):
        csrf = self.sign_in(self.user_id)
        self.assertEqual(self.client.get('/account/delete').status_code, 405)
        self.assertEqual(self.client.post('/account/delete', data={'csrf': 'bad', 'confirmation': 'DELETE'}).status_code, 403)
        self.assertEqual(self.client.post('/account/delete', data={'csrf': csrf, 'confirmation': 'delete'}).status_code, 400)
        with site.connect() as db:
            self.assertIsNotNone(db.execute('SELECT id FROM users WHERE id=?', (self.user_id,)).fetchone())

    def test_customer_deletion_removes_only_related_records_and_sessions(self):
        csrf = self.sign_in(self.user_id)
        result = self.client.post('/account/delete', data={'csrf': csrf, 'confirmation': 'DELETE'}, follow_redirects=False)
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result.headers['location'], '/login?deleted=1')
        self.assertIn('Your account has been deleted.', self.client.get(result.headers['location']).text)
        with site.connect() as db:
            self.assertIsNone(db.execute('SELECT id FROM users WHERE id=?', (self.user_id,)).fetchone())
            self.assertIsNotNone(db.execute('SELECT id FROM users WHERE id=?', (self.other_id,)).fetchone())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sessions WHERE user_id=?', (self.user_id,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM enquiries WHERE customer_id=?', (self.user_id,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM website_ratings WHERE user_id=?', (self.user_id,)).fetchone()[0], 0)

    def test_admin_and_anonymous_cannot_use_customer_deletion(self):
        csrf = self.sign_in(self.admin_id)
        self.assertEqual(self.client.post('/account/delete', data={'csrf': csrf, 'confirmation': 'DELETE'}).status_code, 403)
        self.client.cookies.clear()
        self.assertEqual(self.client.post('/account/delete', data={'csrf': csrf, 'confirmation': 'DELETE'}).status_code, 403)
        with site.connect() as db:
            self.assertIsNotNone(db.execute('SELECT id FROM users WHERE id=?', (self.admin_id,)).fetchone())

    def test_https_security_headers_cookie_and_logout(self):
        self.assertNotIn('strict-transport-security', self.client.get('/').headers)
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://localhost'}):
            with TestClient(site.app, base_url='https://localhost') as secure:
                login = secure.get('/login')
                cookie = login.headers['set-cookie'].lower()
                self.assertIn('secure', cookie)
                self.assertIn('httponly', cookie)
                self.assertIn('samesite=strict', cookie)
                self.assertIn('max-age=31536000', login.headers['strict-transport-security'])
                response = site.Response()
                csrf = site.new_session(response, self.user_id)
                secure.cookies.set(site.COOKIE_NAME, response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1])
                logout = secure.post('/logout', data={'csrf': csrf}, follow_redirects=False)
                self.assertEqual(logout.status_code, 303)
                self.assertEqual(secure.get('/dashboard', follow_redirects=False).status_code, 303)


if __name__ == '__main__':
    unittest.main()
