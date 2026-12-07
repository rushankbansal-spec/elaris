"""Server-side verification providers for email and SMS one-time codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

logger = logging.getLogger('uvicorn.error')


class OTPUnavailable(Exception):
    pass


class OTPRejected(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OTPUnavailable('Unexpected provider redirect')


def read_config(data_dir: Path):
    values = {}
    config_file = data_dir / 'otp_config.json'
    if config_file.is_file():
        try:
            if config_file.stat().st_size > 8192:
                raise ValueError('Configuration is too large')
            values = json.loads(config_file.read_text(encoding='utf-8'))
            if not isinstance(values, dict):
                raise ValueError('Invalid configuration')
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise OTPUnavailable('Invalid OTP configuration') from exc
    return values


def load_config(data_dir: Path):
    values = read_config(data_dir)
    account = os.environ.get('TWILIO_ACCOUNT_SID', values.get('account_sid', ''))
    token = os.environ.get('TWILIO_AUTH_TOKEN', values.get('auth_token', ''))
    service = os.environ.get('TWILIO_VERIFY_SERVICE_SID', values.get('service_sid', ''))
    if not all(isinstance(x, str) for x in (account, token, service)):
        raise OTPUnavailable('Invalid OTP configuration')
    if not re.fullmatch(r'AC[0-9a-fA-F]{32}', account) or not re.fullmatch(r'VA[0-9a-fA-F]{32}', service) or not token.strip():
        raise OTPUnavailable('OTP provider is not configured')
    return account, token, service


class TwilioVerify:
    def __init__(self, data_dir: Path):
        self.account, self.token, self.service = load_config(data_dir)

    def _post(self, resource: str, parameters: dict[str, str]):
        url = f'https://verify.twilio.com/v2/Services/{self.service}/{resource}'
        credentials = base64.b64encode(f'{self.account}:{self.token}'.encode('utf-8')).decode('ascii')
        request = Request(url, data=urlencode(parameters).encode('utf-8'), method='POST', headers={
            'Authorization': 'Basic ' + credentials,
            'Content-Type': 'application/x-www-form-urlencoded',
            'Accept': 'application/json',
        })
        try:
            with build_opener(NoRedirect()).open(request, timeout=10) as response:
                if response.status != 200 and response.status != 201:
                    raise OTPUnavailable('Verification service unavailable')
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise OTPUnavailable('Invalid verification response')
                result = json.loads(payload)
                if not isinstance(result, dict):
                    raise OTPUnavailable('Invalid verification response')
                return result
        except HTTPError as exc:
            if resource == 'VerificationCheck' and exc.code in (400, 404):
                raise OTPRejected('Code invalid or expired') from None
            raise OTPUnavailable('Verification service unavailable') from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise OTPUnavailable('Verification service unavailable') from exc

    def start(self, destination: str, channel: str) -> str:
        result = self._post('Verifications', {'To': destination, 'Channel': channel})
        sid = result.get('sid', '')
        if not re.fullmatch(r'VE[0-9a-fA-F]{32}', str(sid)):
            raise OTPUnavailable('Invalid verification response')
        returned_to = result.get('to')
        if not isinstance(returned_to, str) or result.get('service_sid') != self.service or returned_to.casefold() != destination.casefold() or result.get('channel') != channel or result.get('status') != 'pending':
            raise OTPUnavailable('Invalid verification response')
        return sid

    def check(self, sid: str, code: str, destination: str, channel: str) -> bool:
        result = self._post('VerificationCheck', {'VerificationSid': sid, 'Code': code})
        returned_to = result.get('to')
        if not isinstance(returned_to, str) or result.get('service_sid') != self.service or result.get('sid') != sid or returned_to.casefold() != destination.casefold() or result.get('channel') != channel:
            raise OTPUnavailable('Invalid verification response')
        return result.get('status') == 'approved'


class Msg91Verify:
    def __init__(self, data_dir: Path):
        values = read_config(data_dir)
        self.widget = os.environ.get('MSG91_WIDGET_ID', values.get('widget_id', ''))
        self.auth_key = os.environ.get('MSG91_AUTH_KEY', values.get('auth_key', ''))
        if not isinstance(self.widget, str) or not isinstance(self.auth_key, str) or not self.widget.strip() or not self.auth_key.strip():
            raise OTPUnavailable('OTP provider is not configured')
        if any(ord(c) < 33 or ord(c) > 126 for c in self.widget + self.auth_key):
            raise OTPUnavailable('Invalid OTP configuration')

    def _post(self, resource: str, parameters: dict[str, str]):
        if resource not in ('sendOtp', 'verifyOtp', 'verifyAccessToken'):
            raise OTPUnavailable('Invalid verification request')
        request = Request('https://api.msg91.com/api/v5/widget/' + resource,
            data=json.dumps(parameters).encode('utf-8'), method='POST', headers={
                'authkey': self.auth_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            })
        try:
            with build_opener(NoRedirect()).open(request, timeout=10) as response:
                if response.status != 200:
                    raise OTPUnavailable('Verification service unavailable')
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise OTPUnavailable('Invalid verification response')
                result = json.loads(payload)
                if not isinstance(result, dict):
                    raise OTPUnavailable('Invalid verification response')
                return result
        except HTTPError as exc:
            if resource == 'verifyOtp' and exc.code in (400, 404):
                raise OTPRejected('Code invalid or expired') from None
            raise OTPUnavailable('Verification service unavailable') from None
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise OTPUnavailable('Verification service unavailable') from exc

    def start(self, destination: str, channel: str) -> str:
        identifier = destination.lstrip('+') if channel == 'sms' else destination
        result = self._post('sendOtp', {'widgetId': self.widget, 'identifier': identifier})
        request_id = result.get('message')
        if result.get('type') != 'success' or not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{8,256}', request_id):
            raise OTPUnavailable('Verification service unavailable')
        return request_id

    def check(self, sid: str, code: str, destination: str, channel: str) -> bool:
        result = self._post('verifyOtp', {'widgetId': self.widget, 'reqId': sid, 'otp': code})
        if result.get('type') != 'success':
            raise OTPRejected('Code invalid or expired')
        token = result.get('message')
        if not isinstance(token, str) or not 16 <= len(token) <= 8192 or any(c.isspace() for c in token):
            raise OTPUnavailable('Invalid verification response')
        verified = self._post('verifyAccessToken', {'access-token': token})
        identifier = verified.get('message')
        if verified.get('type') != 'success' or not isinstance(identifier, str):
            raise OTPUnavailable('Invalid verification response')
        expected = destination.lstrip('+') if channel == 'sms' else destination.casefold()
        actual = identifier.strip().lstrip('+') if channel == 'sms' else identifier.strip().casefold()
        if not hmac.compare_digest(expected.encode('utf-8'), actual.encode('utf-8')):
            raise OTPUnavailable('Verified identity did not match')
        return True


def validate_supabase_config(url, key):
    """Only accept hosted project origins and public/anon credentials.

    Local or custom-domain Supabase deployments are not enabled in this build.
    The JWT payload is inspected only to reject privileged keys; it is not
    used to authenticate an end user.
    """
    if not isinstance(url, str) or not isinstance(key, str):
        raise OTPUnavailable('Invalid Supabase configuration')
    url, key = url.strip().rstrip('/'), key.strip()
    if not re.fullmatch(r'https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.supabase\.co', url):
        raise OTPUnavailable('Invalid Supabase project URL')
    if re.fullmatch(r'sb_publishable_[A-Za-z0-9_-]{10,512}', key):
        return url, key
    parts = key.split('.')
    if len(parts) == 3 and len(key) <= 4096 and all(re.fullmatch(r'[A-Za-z0-9_-]+', part) for part in parts):
        try:
            payload = parts[1] + '=' * (-len(parts[1]) % 4)
            claims = json.loads(base64.urlsafe_b64decode(payload).decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise OTPUnavailable('Invalid Supabase public key') from None
        if isinstance(claims, dict) and claims.get('role') == 'anon':
            return url, key
    raise OTPUnavailable('Use only a Supabase publishable or legacy anon key')


class SupabaseEmailOTP:
    """Use Supabase Auth email OTP for the existing ELARIS account flows.

    Supabase verifies the email code. ELARIS keeps its own local account,
    password hashes, sessions and enquiries; Supabase access tokens are discarded.
    """
    def __init__(self, data_dir: Path):
        values = read_config(data_dir)
        url = os.environ.get('SUPABASE_URL', values.get('supabase_url', ''))
        key = os.environ.get('SUPABASE_PUBLISHABLE_KEY', values.get('supabase_publishable_key', ''))
        self.url, self.key = validate_supabase_config(url, key)

    def _post(self, resource: str, parameters: dict):
        if resource not in ('otp', 'verify'):
            raise OTPUnavailable('Invalid verification request')
        request = Request(self.url + '/auth/v1/' + resource,
            data=json.dumps(parameters).encode('utf-8'), method='POST', headers={
                'apikey': self.key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            })
        try:
            with build_opener(NoRedirect()).open(request, timeout=10) as response:
                if not 200 <= response.status < 300:
                    raise OTPUnavailable('Verification service unavailable')
                payload = response.read(65537)
                if len(payload) > 65536:
                    raise OTPUnavailable('Invalid verification response')
                result = json.loads(payload) if payload else {}
                if not isinstance(result, dict):
                    raise OTPUnavailable('Invalid verification response')
                return result
        except HTTPError as exc:
            try:
                if resource == 'verify' and exc.code in (400, 422):
                    raise OTPRejected('Code invalid or expired') from None
                if resource == 'verify' and exc.code == 403:
                    try:
                        payload = json.loads(exc.read(4096))
                    except (ValueError, OSError):
                        payload = None
                    if isinstance(payload, dict) and payload.get('error_code', payload.get('code')) == 'otp_expired':
                        raise OTPRejected('Code invalid or expired') from None
                if resource == 'otp':
                    known_codes = {'over_email_send_rate_limit', 'over_request_rate_limit',
                        'email_address_invalid', 'email_address_not_authorized',
                        'email_provider_disabled', 'signup_disabled', 'captcha_failed',
                        'validation_failed', 'unexpected_failure', 'invalid_api_key'}
                    try:
                        payload = json.loads(exc.read(4096))
                        code = payload.get('error_code', payload.get('code')) if isinstance(payload, dict) else None
                    except (ValueError, OSError):
                        code = None
                    if not isinstance(code, str) or code not in known_codes:
                        code = 'other'
                    logger.warning('Supabase email request failed: HTTP %s, code %s', exc.code, code)
                raise OTPUnavailable('Verification service unavailable') from None
            finally:
                exc.close()
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            if resource == 'otp':
                logger.warning('Supabase email request failed due to a connection or response error (%s)', type(exc).__name__)
            raise OTPUnavailable('Verification service unavailable') from exc

    def start(self, destination: str, channel: str) -> str:
        if channel != 'email':
            raise OTPUnavailable('Invalid verification channel')
        self._post('otp', {'email': destination, 'create_user': True})
        # Supabase does not return a verification SID. ELARIS binds this marker
        # to the requesting session, destination, expiration and attempt limit.
        return 'supabase.' + secrets.token_hex(16)

    def check(self, sid: str, code: str, destination: str, channel: str) -> bool:
        if channel != 'email' or not re.fullmatch(r'supabase\.[0-9a-f]{32}', sid):
            raise OTPUnavailable('Invalid verification request')
        if not re.fullmatch(r'[0-9]{4,10}', code):
            raise OTPRejected('Invalid code')
        result = self._post('verify', {'email': destination, 'token': code, 'type': 'email'})
        user = result.get('user')
        if not isinstance(user, dict) or not isinstance(user.get('email'), str):
            raise OTPUnavailable('Invalid verification response')
        if user['email'].casefold() != destination.casefold():
            raise OTPUnavailable('Verified identity did not match')
        if not isinstance(user.get('email_confirmed_at'), str) or not user['email_confirmed_at']:
            raise OTPUnavailable('Email not confirmed by verification provider')
        if not isinstance(result.get('access_token'), str) or not result['access_token']:
            raise OTPUnavailable('Invalid verification response')
        return True


class SMTPEmailOTP:
    def __init__(self, data_dir: Path):
        values = read_config(data_dir)
        self.data_dir = data_dir
        self.host = os.environ.get('ELARIS_SMTP_HOST', values.get('smtp_host', 'smtp-relay.brevo.com'))
        self.user = os.environ.get('ELARIS_SMTP_USER', values.get('smtp_user', ''))
        self.password = os.environ.get('ELARIS_SMTP_PASSWORD', values.get('smtp_password', ''))
        self.sender = os.environ.get('ELARIS_SMTP_FROM', values.get('smtp_from', ''))
        raw_port = os.environ.get('ELARIS_SMTP_PORT', values.get('smtp_port', 587))
        try:
            self.port = int(raw_port)
        except (TypeError, ValueError):
            raise OTPUnavailable('Invalid email configuration') from None
        if not all(isinstance(x, str) and x.strip() for x in (self.host, self.user, self.password, self.sender)):
            raise OTPUnavailable('Email OTP is not configured')
        if self.port not in (465, 587, 2525) or not re.fullmatch(r'[A-Za-z0-9.-]{1,253}', self.host):
            raise OTPUnavailable('Invalid email configuration')
        if not re.fullmatch(r'[^@\s]{1,64}@[^@\s]{1,185}\.[^@\s]{2,}', self.sender):
            raise OTPUnavailable('Invalid email configuration')
        if any('\r' in x or '\n' in x for x in (self.host, self.user, self.password, self.sender)):
            raise OTPUnavailable('Invalid email configuration')

    def _key(self):
        configured = os.environ.get('ELARIS_OTP_HMAC_SECRET', '')
        if configured:
            try:
                key = bytes.fromhex(configured)
            except ValueError:
                raise OTPUnavailable('Invalid OTP secret') from None
            if len(key) != 32:
                raise OTPUnavailable('Invalid OTP secret')
            return key
        self.data_dir.mkdir(parents=True, exist_ok=True)
        path = self.data_dir / 'otp_hmac.key'
        try:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, 'wb') as output:
                    output.write(secrets.token_bytes(32))
            key = path.read_bytes()
        except OSError as exc:
            raise OTPUnavailable('Could not access OTP secret') from exc
        if len(key) != 32:
            raise OTPUnavailable('Invalid OTP secret')
        return key

    def _digest(self, destination: str, nonce: str, code: str):
        value = (destination.casefold() + '\0' + nonce + '\0' + code).encode('utf-8')
        return hmac.new(self._key(), value, hashlib.sha256).hexdigest()

    def start(self, destination: str, channel: str) -> str:
        if channel != 'email':
            raise OTPUnavailable('Invalid verification channel')
        nonce = secrets.token_hex(16)
        code = f'{secrets.randbelow(1000000):06d}'
        digest = self._digest(destination, nonce, code)
        message = EmailMessage()
        message['From'] = formataddr(('ELARIS', self.sender))
        message['To'] = destination
        message['Subject'] = 'Your ELARIS verification code'
        message.set_content('Your ELARIS verification code is: ' + code + '\n\nThis code expires in 10 minutes. If you did not request it, you can ignore this email.\n')
        try:
            context = ssl.create_default_context()
            if self.port == 465:
                with smtplib.SMTP_SSL(self.host, self.port, timeout=10, context=context) as smtp:
                    smtp.login(self.user, self.password)
                    smtp.send_message(message)
            else:
                with smtplib.SMTP(self.host, self.port, timeout=10) as smtp:
                    smtp.ehlo()
                    smtp.starttls(context=context)
                    smtp.ehlo()
                    smtp.login(self.user, self.password)
                    smtp.send_message(message)
        except (smtplib.SMTPException, OSError, ssl.SSLError, ValueError) as exc:
            raise OTPUnavailable('Email delivery unavailable') from exc
        return 'email.' + nonce + '.' + digest

    def check(self, sid: str, code: str, destination: str, channel: str) -> bool:
        match = re.fullmatch(r'email\.([0-9a-f]{32})\.([0-9a-f]{64})', sid)
        if channel != 'email' or not match:
            raise OTPUnavailable('Invalid verification request')
        return hmac.compare_digest(match.group(2), self._digest(destination, match.group(1), code))


def configured_provider(data_dir: Path, channel: str):
    values = read_config(data_dir)
    if channel == 'email':
        name = os.environ.get('ELARIS_EMAIL_OTP_PROVIDER', values.get('email_provider', 'smtp'))
    elif channel == 'sms':
        name = os.environ.get('ELARIS_SMS_OTP_PROVIDER', values.get('sms_provider', 'msg91'))
    else:
        raise OTPUnavailable('Invalid verification channel')
    if not isinstance(name, str):
        raise OTPUnavailable('Invalid OTP configuration')
    name = name.strip().lower()
    if name == 'supabase' and channel == 'email':
        return SupabaseEmailOTP(data_dir)
    if name == 'smtp' and channel == 'email':
        return SMTPEmailOTP(data_dir)
    if name == 'msg91':
        return Msg91Verify(data_dir)
    if name == 'twilio':
        return TwilioVerify(data_dir)
    raise OTPUnavailable('Unknown OTP provider')
