# ELARIS — email-only authentication

The original visual design is retained. The sign-in and customer registration
forms request email addresses and one-time codes instead of passwords. The same
code mechanism signs in existing administrator accounts based on their stored
admin email; new public users are always created as customers. Admin setup is a
local command requiring an administrator's name and email address, not a password.

Password sign-in, password creation/reset and SMS sign-in web endpoints are
disabled. On first startup after upgrading, existing sessions are revoked once;
account and enquiry records remain. Password hashes for already verified users
may remain in SQLite for compatibility, but are not accepted by this web app.
Previously pending password/SMS challenges are not accepted. Users whose existing
accounts have only a phone number cannot use email-only sign-in without a
separate recovery and email-linking process; do not overwrite their records.

Supabase Auth handles email OTP verification when configured, while Brevo can be
configured within Supabase to deliver messages. The user's OTP is not stored by
ELARIS, and Supabase session tokens are not persisted by the integration. The
email addresses and local account/enquiry data remain as described in README.
Real provider delivery and administrator mailbox access must be tested after
project setup. The included tests use a fake OTP provider; they do not send mail.

The website remains a local development application. Real deployment requires
HTTPS, host/proxy configuration, secure cookies, production backups and storage,
anti-abuse and independent security review. Company details, product labels and
draft privacy/terms require confirmation before publishing.
