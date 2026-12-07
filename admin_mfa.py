"""Supabase-managed second factor for privileged sign-in.

Pending provider sessions are kept only in memory, never in cookies or logs.
Run one application worker; restarting it invalidates unfinished sign-ins.
Factor enrollment is deliberately not available from the public website.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from supabase_auth import SyncGoTrueClient

from otp_provider import validate_supabase_config


class MFAError(Exception):
    pass


@dataclass
class PendingMFA:
    client: SyncGoTrueClient
    user_id: int
    email: str
    subject: str
    factor_id: str
    challenge_id: str
    expires_at: float
    attempts: int = 0
    busy: bool = False


class AdminMFA:
    def __init__(self, client_factory=SyncGoTrueClient, max_pending=256):
        self.client_factory = client_factory
        self.max_pending = max_pending
        self.pending = {}
        self.lock = threading.Lock()

    def _claims(self, client, token, issuer, subject, email, level):
        result = client.get_claims(token)
        claims = result.get('claims') if isinstance(result, dict) else None
        if not isinstance(claims, dict):
            raise MFAError('Invalid provider claims')
        audience = claims.get('aud')
        valid_audience = audience == 'authenticated' or (isinstance(audience, list) and 'authenticated' in audience)
        if (claims.get('iss') != issuer or not valid_audience or claims.get('sub') != subject
                or str(claims.get('email', '')).casefold() != email.casefold()
                or claims.get('aal') != level or not isinstance(claims.get('exp'), (int, float))
                or claims['exp'] <= time.time()):
            raise MFAError('Invalid provider claims')

    def begin(self, binding, user_id, email, code, url, key):
        try:
            url, key = validate_supabase_config(url, key)
            client = self.client_factory(url=url + '/auth/v1', headers={'apikey': key},
                                         auto_refresh_token=False, persist_session=False)
            response = client.verify_otp({'email': email, 'token': code, 'type': 'email'})
            user, session = response.user, response.session
            if not user or not session or not user.id or not user.email or user.email.casefold() != email.casefold() or not user.email_confirmed_at:
                raise MFAError('Invalid verified identity')
            self._claims(client, session.access_token, url + '/auth/v1', str(user.id), email, 'aal1')
            factors = client.mfa.list_factors().totp
            if not factors:
                raise MFAError('No verified authenticator is enrolled')
            factor = factors[0]
            challenge = client.mfa.challenge({'factor_id': str(factor.id)})
            pending = PendingMFA(client, user_id, email, str(user.id), str(factor.id), str(challenge.id),
                                 min(float(challenge.expires_at), time.time() + 300))
            with self.lock:
                self._purge()
                if len(self.pending) >= self.max_pending and binding not in self.pending:
                    raise MFAError('Too many pending sign-ins')
                old = self.pending.get(binding)
                if old and old.busy:
                    raise MFAError('Verification already in progress')
                if old:
                    self.pending.pop(binding)
                    old.client.close()
                self.pending[binding] = pending
            return True
        except Exception as exc:
            if 'client' in locals() and not any(item.client is client for item in list(self.pending.values())):
                client.close()
            raise MFAError('Unable to start administrator verification') from exc

    def _purge(self):
        now = time.time()
        for key, item in list(self.pending.items()):
            if item.expires_at <= now and not item.busy:
                self.pending.pop(key).client.close()

    def exists(self, binding):
        with self.lock:
            self._purge()
            return binding in self.pending

    def verify(self, binding, code, url):
        with self.lock:
            self._purge()
            item = self.pending.get(binding)
            if not item or item.busy or item.attempts >= 5:
                raise MFAError('Verification expired')
            item.busy = True
            item.attempts += 1
        try:
            result = item.client.mfa.verify({'factor_id': item.factor_id, 'challenge_id': item.challenge_id, 'code': code})
            self._claims(item.client, result.access_token, url.rstrip('/') + '/auth/v1', item.subject, item.email, 'aal2')
            if str(result.user.id) != item.subject or not result.user.email or result.user.email.casefold() != item.email.casefold():
                raise MFAError('Identity mismatch')
            with self.lock:
                if item.expires_at <= time.time() or self.pending.get(binding) is not item:
                    raise MFAError('Verification expired')
                self.pending.pop(binding)
            return item.user_id, item.email
        except Exception as exc:
            with self.lock:
                item.busy = False
                if item.attempts >= 5 and self.pending.get(binding) is item:
                    self.pending.pop(binding)
            raise MFAError('Authenticator code invalid or expired') from exc
        finally:
            with self.lock:
                retained = self.pending.get(binding) is item
            if not retained:
                item.client.close()

    def discard(self, binding):
        with self.lock:
            item = self.pending.pop(binding, None)
            if item and not item.busy:
                item.client.close()

