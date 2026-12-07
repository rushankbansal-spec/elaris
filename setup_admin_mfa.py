"""Enroll a local administrator's authenticator. Run privately, never in CI."""
import getpass
import sys

from supabase_auth import SyncGoTrueClient

import app
from admin_mfa import AdminMFA
from otp_provider import SupabaseEmailOTP


def main():
    app.init_db()
    email = app.normalise_email(input('Existing administrator email: '))
    with app.connect() as db:
        admin = db.execute("SELECT id FROM users WHERE email=? AND role='admin'", (email,)).fetchone()
    if not admin:
        raise ValueError('That email is not an administrator in this database.')
    provider = app.otp_provider('email')
    if not isinstance(provider, SupabaseEmailOTP):
        raise ValueError('Configure Supabase email sign-in first.')
    client = SyncGoTrueClient(url=provider.url + '/auth/v1', headers={'apikey': provider.key},
                              auto_refresh_token=False, persist_session=False)
    try:
        client.sign_in_with_otp({'email': email, 'options': {'should_create_user': False}})
        code = getpass.getpass('Enter the email code (input is hidden): ').strip()
        response = client.verify_otp({'email': email, 'token': code, 'type': 'email'})
        if not response.user or not response.session or not response.user.email_confirmed_at or response.user.email.casefold() != email.casefold():
            raise ValueError('Email identity could not be verified.')
        AdminMFA()._claims(client, response.session.access_token, provider.url + '/auth/v1', str(response.user.id), email, 'aal1')
        if client.mfa.list_factors().totp:
            print('An authenticator is already enrolled for this account. No changes made.')
            return
        factor = client.mfa.enroll({'factor_type': 'totp', 'friendly_name': 'ELARIS administrator', 'issuer': 'ELARIS'})
        if not factor.totp or not factor.totp.secret:
            raise ValueError('The provider did not return an authenticator setup key.')
        print('\nIn your authenticator app, choose Add account > Enter a setup key.')
        print('Account: ' + email)
        print('Setup key: ' + factor.totp.secret)
        print('Keep this key private. Do not share it or save it in a repository.\n')
        auth_code = getpass.getpass('Enter the current authenticator code (input is hidden): ').strip()
        verified = client.mfa.challenge_and_verify({'factor_id': factor.id, 'code': auth_code})
        AdminMFA()._claims(client, verified.access_token, provider.url + '/auth/v1', str(response.user.id), email, 'aal2')
        print('Authenticator successfully enrolled for this administrator.')
    finally:
        client.close()


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt):
        print('\nAuthenticator setup was not completed. Check your email and try again.', file=sys.stderr)
        sys.exit(1)
