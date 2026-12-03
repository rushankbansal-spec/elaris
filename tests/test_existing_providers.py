import re
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import bcrypt
from fastapi.testclient import TestClient

import app as site
from otp_provider import OTPRejected, OTPUnavailable, Msg91Verify, SMTPEmailOTP, TwilioVerify, configured_provider


def hidden(response, name):
    match = re.search(r'name="' + re.escape(name) + r'" value="([^"]+)"', response.text)
    if not match:
        raise AssertionError('Missing field: ' + name)
    return match.group(1)


class FakeVerify:
    def __init__(self):
        self.items = {}
        self.on_check = None

    def start(self, destination, channel):
        sid = 'VE' + format(len(self.items) + 1, '032x')
        self.items[sid] = {'destination': destination, 'channel': channel, 'used': False}
        return sid

    def check(self, sid, code, destination, channel):
        if self.on_check:
            self.on_check()
        item = self.items[sid]
        assert item['destination'] == destination and item['channel'] == channel
        if item['used'] or code != '123456':
            return False
        item['used'] = True
        return True


class ProviderTests(unittest.TestCase):
    def test_free_tier_smtp_code_is_verified_without_storing_plaintext(self):
        sent = []
        class FakeSMTP:
            def __init__(self, host, port, timeout):
                self.host, self.port = host, port
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def ehlo(self): pass
            def starttls(self, context): pass
            def login(self, user, password):
                self.user = user
            def send_message(self, message): sent.append(message)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'otp_config.json').write_text(json.dumps({
                'smtp_user': 'login@example.com', 'smtp_password': 'test-secret',
                'smtp_from': 'verified@example.com', 'widget_id': 'widget123', 'auth_key': 'fake-key',
            }), encoding='utf8')
            with patch.dict(os.environ, {'ELARIS_OTP_HMAC_SECRET': '', 'ELARIS_EMAIL_OTP_PROVIDER': 'smtp',
                    'ELARIS_SMS_OTP_PROVIDER': 'msg91', 'MSG91_WIDGET_ID': 'widget123', 'MSG91_AUTH_KEY': 'fake-key',
                    'ELARIS_SMTP_HOST': 'smtp-relay.brevo.com', 'ELARIS_SMTP_PORT': '587',
                    'ELARIS_SMTP_USER': 'login@example.com', 'ELARIS_SMTP_PASSWORD': 'test-secret',
                    'ELARIS_SMTP_FROM': 'verified@example.com'}), \
                 patch('otp_provider.smtplib.SMTP', FakeSMTP), \
                 patch('otp_provider.secrets.randbelow', return_value=12345):
                email = configured_provider(root, 'email')
                self.assertIsInstance(email, SMTPEmailOTP)
                self.assertIsInstance(configured_provider(root, 'sms'), Msg91Verify)
                sid = email.start('buyer@example.com', 'email')
                self.assertEqual(len(sent), 1)
                self.assertIn('012345', sent[0].get_content())
                self.assertEqual(sent[0]['To'], 'buyer@example.com')
                self.assertTrue(email.check(sid, '012345', 'buyer@example.com', 'email'))
                self.assertFalse(email.check(sid, '999999', 'buyer@example.com', 'email'))
                self.assertFalse(email.check(sid, '012345', 'other@example.com', 'email'))
                self.assertEqual((root / 'otp_hmac.key').stat().st_size, 32)

    def test_msg91_validates_access_token_and_verified_number(self):
        provider = object.__new__(Msg91Verify)
        provider.widget = 'widget123'
        provider.auth_key = 'fake-key'
        calls = []
        def respond(resource, params):
            calls.append((resource, params))
            if resource == 'sendOtp': return {'type': 'success', 'message': 'request12345'}
            if resource == 'verifyOtp': return {'type': 'success', 'message': 'jwt.test.token.valid'}
            return {'type': 'success', 'message': '919876543210'}
        provider._post = respond
        request_id = provider.start('+919876543210', 'sms')
        self.assertEqual(calls[0], ('sendOtp', {'widgetId': 'widget123', 'identifier': '919876543210'}))
        self.assertTrue(provider.check(request_id, '123456', '+919876543210', 'sms'))
        self.assertEqual(calls[-1], ('verifyAccessToken', {'access-token': 'jwt.test.token.valid'}))
        with self.assertRaises(OTPUnavailable):
            provider.check(request_id, '123456', '+919999999999', 'sms')
        provider._post = lambda resource, params: {'type': 'error', 'message': 'Invalid OTP'}
        with self.assertRaises(OTPRejected):
            provider.check(request_id, '000000', '+919876543210', 'sms')

    def test_twilio_start_sends_channel_and_validates_destination(self):
        provider = object.__new__(TwilioVerify)
        provider.service = 'VA' + 'a' * 32
        sid = 'VE' + 'b' * 32
        response = {'sid': sid, 'service_sid': provider.service, 'to': 'customer@example.com', 'channel': 'email', 'status': 'pending'}
        calls = []
        provider._post = lambda resource, params: calls.append((resource, params)) or response
        self.assertEqual(provider.start('customer@example.com', 'email'), sid)
        self.assertEqual(calls[0], ('Verifications', {'To': 'customer@example.com', 'Channel': 'email'}))
        response['channel'] = 'sms'
        with self.assertRaises(OTPUnavailable):
            provider.start('customer@example.com', 'email')

    def test_twilio_check_requires_matching_verified_identity(self):
        provider = object.__new__(TwilioVerify)
        provider.service = 'VA' + 'a' * 32
        sid = 'VE' + 'b' * 32
        response = {'sid': sid, 'service_sid': provider.service, 'to': '+919876543210', 'channel': 'sms', 'status': 'approved'}
        calls = []
        provider._post = lambda resource, params: calls.append((resource, params)) or response
        self.assertTrue(provider.check(sid, '123456', '+919876543210', 'sms'))
        self.assertEqual(calls[0][1], {'VerificationSid': sid, 'Code': '123456'})
        response['to'] = '+919999999999'
        with self.assertRaises(OTPUnavailable):
            provider.check(sid, '123456', '+919876543210', 'sms')
        response['to'], response['status'] = '+919876543210', 'pending'
        self.assertFalse(provider.check(sid, '123456', '+919876543210', 'sms'))

