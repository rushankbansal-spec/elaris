import os
import io
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as Obj
from unittest.mock import patch
from contextlib import redirect_stdout

from fastapi.testclient import TestClient
import app as site
from admin_mfa import AdminMFA, MFAError

URL = 'https://example.supabase.co'
KEY = 'sb_publishable_abcdefghijklmnop'


class FakeAuth:
    bad_claim = None
    factor_present = True

    def __init__(self, **kwargs):
        self.user = Obj(id='provider-id', email='admin@example.com', email_confirmed_at='yes')
        self.mfa = self
        self.closed = False

    def verify_otp(self, params):
        if params['token'] != '123456':
            raise ValueError('wrong email code')
        return Obj(user=self.user, session=Obj(access_token='first'))

    def get_claims(self, token):
        claims = {'iss': URL + '/auth/v1', 'aud': 'authenticated', 'sub': 'provider-id',
                  'email': 'admin@example.com', 'aal': 'aal2' if token == 'second' else 'aal1',
                  'exp': time.time() + 600}
        if self.bad_claim:
            claims[self.bad_claim] = 'forged'
        return {'claims': claims}

    def list_factors(self):
        return Obj(totp=[Obj(id='factor-id')] if self.factor_present else [])

    def challenge(self, params):
        return Obj(id='challenge-id', expires_at=time.time() + 300)

    def verify(self, params):
        if params['code'] != '654321':
            raise ValueError('wrong authenticator code')
        return Obj(access_token='second', user=self.user)

    def close(self):
        self.closed = True


class FakeProvider:
    url, key = URL, KEY
    def start(self, destination, channel):
        return 'test-sid'


def hidden(response, name):
    return re.search(r'name="' + name + r'" value="([^"]+)"', response.text).group(1)


class AdminMFATests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.previous = site.DATA_DIR, site.DB_PATH, site.otp_provider, site.admin_mfa
        site.DATA_DIR = Path(self.tmp.name)
        site.DB_PATH = site.DATA_DIR / 'test.sqlite3'
        site.otp_provider = lambda channel: FakeProvider()
        site.admin_mfa = AdminMFA(client_factory=FakeAuth)
        self.env = patch.dict(os.environ, {'ELARIS_PUBLIC_URL': 'https://localhost', 'ELARIS_AUTO_BACKUP': '0', 'ELARIS_ENABLE_ADMIN_MFA': '1'})
        self.env.start()
        self.provider_patch = patch.object(site, 'SupabaseEmailOTP', FakeProvider)
        self.provider_patch.start()
        self.client = TestClient(site.app, base_url='https://localhost')
        self.client.__enter__()
        with site.connect() as db:
            db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)")

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.provider_patch.stop()
        self.env.stop()
        site.DATA_DIR, site.DB_PATH, site.otp_provider, site.admin_mfa = self.previous
        FakeAuth.bad_claim = None
        FakeAuth.factor_present = True
        self.tmp.cleanup()

    def first_factor(self):
        page = self.client.get('/login')
        started = self.client.post('/auth/otp/start', data={'csrf': hidden(page, 'csrf'), 'channel': 'email',
            'purpose': 'login', 'destination': 'admin@example.com'}, follow_redirects=False)
        return self.client.post('/auth/otp/check', data={'csrf': hidden(started, 'csrf'),
            'challenge_id': hidden(started, 'challenge_id'), 'code': '123456'}, follow_redirects=False)

    def test_admin_requires_both_factors_and_csrf(self):
        result = self.first_factor()
        self.assertEqual(result.headers['location'], '/auth/admin/mfa')
        self.assertEqual(self.client.get('/dashboard', follow_redirects=False).status_code, 303)
        page = self.client.get('/auth/admin/mfa')
        csrf = hidden(page, 'csrf')
        self.assertEqual(self.client.post('/auth/admin/mfa', data={'csrf': 'bad', 'code': '654321'}).status_code, 403)
        self.assertEqual(self.client.post('/auth/admin/mfa', data={'csrf': csrf, 'code': '000000'}).status_code, 400)
        result = self.client.post('/auth/admin/mfa', data={'csrf': csrf, 'code': '654321'}, follow_redirects=False)
        self.assertEqual(result.headers['location'], '/dashboard')
        self.assertIn('ADMIN DASHBOARD', self.client.get('/dashboard').text)
        self.assertEqual(self.client.post('/auth/admin/mfa', data={'csrf': csrf, 'code': '654321'}).status_code, 403)

    def test_missing_factor_and_forged_claims_fail_closed(self):
        for bad in ('iss', 'aud', 'sub', 'email', 'aal', 'exp'):
            manager = AdminMFA(client_factory=FakeAuth)
            FakeAuth.bad_claim = bad
            with self.assertRaises(MFAError):
                manager.begin('session', 1, 'admin@example.com', '123456', URL, KEY)
            self.assertFalse(manager.exists('session'))
        FakeAuth.bad_claim = None
        FakeAuth.factor_present = False
        self.assertEqual(self.first_factor().status_code, 400)
        self.assertEqual(self.client.get('/dashboard', follow_redirects=False).status_code, 303)

    def test_five_wrong_codes_end_challenge(self):
        self.first_factor()
        page = self.client.get('/auth/admin/mfa')
        csrf = hidden(page, 'csrf')
        for _ in range(5):
            self.assertEqual(self.client.post('/auth/admin/mfa', data={'csrf': csrf, 'code': '000000'}).status_code, 400)
        self.assertEqual(self.client.get('/auth/admin/mfa', follow_redirects=False).status_code, 303)
        self.assertEqual(self.client.get('/dashboard', follow_redirects=False).status_code, 303)

    def test_second_factor_rejects_wrong_assurance_and_changed_identity(self):
        manager = AdminMFA(client_factory=FakeAuth)
        manager.begin('session', 1, 'admin@example.com', '123456', URL, KEY)
        FakeAuth.bad_claim = 'aal'
        with self.assertRaises(MFAError):
            manager.verify('session', '654321', URL)
        FakeAuth.bad_claim = None
        manager.pending['session'].client.user.email = 'other@example.com'
        with self.assertRaises(MFAError):
            manager.verify('session', '654321', URL)
        manager.discard('session')

    def test_expired_pending_challenge_cannot_authenticate(self):
        manager = AdminMFA(client_factory=FakeAuth)
        manager.begin('session', 1, 'admin@example.com', '123456', URL, KEY)
        manager.pending['session'].expires_at = time.time() - 1
        with self.assertRaises(MFAError):
            manager.verify('session', '654321', URL)
        self.assertFalse(manager.exists('session'))

    def test_live_check_uses_isolated_database_and_verifies_logout(self):
        from scripts.check_admin_mfa_live import main
        original_dir, original_db = site.DATA_DIR, site.DB_PATH
        with patch('builtins.input', return_value='admin@example.com'), patch('getpass.getpass', side_effect=['123456', '654321']), redirect_stdout(io.StringIO()) as output:
            main()
        self.assertIn('Live provider check passed', output.getvalue())
        site.DATA_DIR, site.DB_PATH = original_dir, original_db
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0], 1)
        self.assertTrue(original_db.exists())

