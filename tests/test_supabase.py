import base64
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from fastapi.testclient import TestClient
import app as site
from otp_provider import OTPRejected, OTPUnavailable, SupabaseEmailOTP, configured_provider, validate_supabase_config

URL = 'https://elarisexample.supabase.co'
KEY = 'sb_publishable_abcdefghijklmnop'


def hidden(response, name):
    return re.search(r'name="' + re.escape(name) + r'" value="([^"]+)"', response.text).group(1)


def jwt(role):
    payload = base64.urlsafe_b64encode(json.dumps({'role': role}).encode()).decode().rstrip('=')
    return 'header.' + payload + '.signature'


class FakeResponse:
    def __init__(self, result, status=200):
        self.status = status
        self.body = json.dumps(result).encode('utf8')
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, limit): return self.body[:limit]


class FakeSupabase:
    def __init__(self):
        self.requests = []
    def open(self, request, timeout):
        data = json.loads(request.data)
        self.requests.append((request.full_url, dict(request.header_items()), data))
        if request.full_url.endswith('/otp'):
            return FakeResponse({})
        if data.get('token') != '123456':
            raise HTTPError(request.full_url, 400, 'Invalid', {}, io.BytesIO())
        return FakeResponse({'access_token': 'mock-user-token', 'user': {
            'email': data['email'], 'email_confirmed_at': '2026-01-01T00:00:00Z'}})


class SupabaseProviderTests(unittest.TestCase):
    def test_expired_code_is_rejected_when_supabase_returns_403(self):
        provider = object.__new__(SupabaseEmailOTP)
        provider.url, provider.key = URL, KEY
        error = HTTPError(URL + '/auth/v1/verify', 403, 'Forbidden', {},
                          io.BytesIO(b'{"error_code":"otp_expired"}'))
        with patch('otp_provider.build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaises(OTPRejected):
                provider.check('supabase.' + 'a' * 32, '123456', 'buyer@example.com', 'email')

    def test_validation_accepts_only_safe_project_url_and_public_key(self):
        self.assertEqual(validate_supabase_config(URL + '/', KEY), (URL, KEY))
        self.assertEqual(validate_supabase_config(URL, jwt('anon'))[0], URL)
        for url in ['http://elarisexample.supabase.co', 'https://elarisexample.supabase.co.evil.test',
                    'https://elarisexample.supabase.co/path', 'https://user:pass@elarisexample.supabase.co']:
            with self.subTest(url=url), self.assertRaises(OTPUnavailable):
                validate_supabase_config(url, KEY)
        for key in ['sb_secret_abcdefghijklmnop', jwt('service_role'), 'invalid']:
            with self.subTest(key=key[:8]), self.assertRaises(OTPUnavailable):
                validate_supabase_config(URL, key)

    def test_request_and_verification_match_email_and_reject_invalid_code(self):
        fake = FakeSupabase()
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'ELARIS_EMAIL_OTP_PROVIDER':'supabase',
                'SUPABASE_URL':URL, 'SUPABASE_PUBLISHABLE_KEY':KEY}), patch('otp_provider.build_opener', return_value=fake):
            provider = configured_provider(Path(tmp), 'email')
            self.assertIsInstance(provider, SupabaseEmailOTP)
            sid = provider.start('buyer@example.com', 'email')
            self.assertEqual(fake.requests[0][0], URL + '/auth/v1/otp')
            self.assertEqual(fake.requests[0][2], {'email':'buyer@example.com', 'create_user':True})
            self.assertEqual(fake.requests[0][1]['Apikey'], KEY)
            with self.assertRaises(OTPRejected):
                provider.check(sid, '000000', 'buyer@example.com', 'email')
            self.assertTrue(provider.check(sid, '123456', 'buyer@example.com', 'email'))
            self.assertEqual(fake.requests[-1][2], {'email':'buyer@example.com', 'token':'123456', 'type':'email'})
            with self.assertRaises(OTPUnavailable):
                provider.start('buyer@example.com', 'sms')

    def test_check_fails_closed_on_unexpected_user_or_missing_token(self):
        provider = object.__new__(SupabaseEmailOTP)
        sid = 'supabase.' + 'a' * 32
        responses = [
            {'access_token':'x', 'user':{'email':'another@example.com','email_confirmed_at':'yes'}},
            {'access_token':'x', 'user':{'email':'buyer@example.com'}},
            {'user':{'email':'buyer@example.com','email_confirmed_at':'yes'}},
        ]
        for response in responses:
            provider._post = lambda _resource, _parameters, response=response: response
            with self.assertRaises(OTPUnavailable):
                provider.check(sid, '123456', 'buyer@example.com', 'email')

    def test_signup_uses_supabase_before_creating_customer(self):
        fake = FakeSupabase()
        with tempfile.TemporaryDirectory() as tmp:
            old_dir, old_db = site.DATA_DIR, site.DB_PATH
            site.DATA_DIR, site.DB_PATH = Path(tmp), Path(tmp) / 'test.sqlite3'
            try:
                with patch.dict(os.environ, {'ELARIS_EMAIL_OTP_PROVIDER':'supabase', 'SUPABASE_URL':URL,
                        'SUPABASE_PUBLISHABLE_KEY':KEY}), patch('otp_provider.build_opener', return_value=fake):
                    with TestClient(site.app, base_url='http://localhost') as client:
                        page = client.get('/signup')
                        result = client.post('/auth/otp/start', data={'csrf': hidden(page,'csrf'), 'name':'Buyer',
                            'destination':'buyer@example.com', 'channel':'email', 'purpose':'login'}, follow_redirects=False)
                        self.assertEqual(result.status_code, 200)
                        with site.connect() as db:
                            self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0], 0)
                        payload={'csrf':hidden(result,'csrf'),'challenge_id':hidden(result,'challenge_id'),'code':'000000'}
                        self.assertEqual(client.post('/auth/otp/check', data=payload, follow_redirects=False).status_code, 400)
                        payload['code']='123456'
                        self.assertEqual(client.post('/auth/otp/check', data=payload, follow_redirects=False).status_code, 303)
                        with site.connect() as db:
                            row=db.execute('SELECT email,email_verified,password_hash FROM users').fetchone()
                            self.assertEqual((row['email'], row['email_verified'],row['password_hash']), ('buyer@example.com',1,None))
            finally:
                site.DATA_DIR, site.DB_PATH = old_dir, old_db

if __name__ == '__main__': unittest.main()
