# ELARIS deployment preparation

This is a preparation guide. No public deployment, purchase, DNS change, or
hosting account has been created.

## Application and data

ELARIS is a Python FastAPI service, not just the standalone HTML preview.
Accounts, enquiries and ratings are stored in SQLite. A production host must
support a long-running Python web service and a private, persistent filesystem.
Use a single application instance with this SQLite setup. Multiple replicas or
an ephemeral filesystem require a different database architecture.

An example is a paid Render web service with a persistent disk mounted at
`/var/data`; Render's free web services do not support persistent disks. See
https://render.com/docs/disks and https://render.com/docs/free for current
features and limitations. This is an option for review, not a selected or
ordered service.

## Before any public launch

1. Enroll the administrator's authenticator using `npm run setup-admin-mfa`,
   then test the managed Supabase second factor end-to-end on staging. The
   integration has simulated-provider tests but is not yet verified live.
   Public admin sign-in remains blocked unless explicitly enabled after setup.
2. Select a host, verify its current charges and limits, and choose a domain.
   Configure HTTPS, correct trusted-proxy/client-IP handling and monitoring.
3. Configure the following environment values through the host's secret/settings
   system; never publish the real values in the source repository:
   - `ELARIS_PUBLIC_URL`: final HTTPS origin, for example
     `https://www.example.com`.
   - `ELARIS_DATA_DIR`: a private persistent mount, for example `/var/data`.
   - `ELARIS_ENABLE_ADMIN_MFA=1` only after enrollment and staging verification.
   - `ELARIS_EMAIL_OTP_PROVIDER=supabase`, `SUPABASE_URL` and
     `SUPABASE_PUBLISHABLE_KEY`. Use a publishable/anon key, never a
     secret/service-role key in client-visible content.
   - Optional `ELARIS_NOTIFY_*` SMTP credentials only if staff enquiry
     emails are enabled. These are separate from Supabase's OTP email settings.
4. Secure and test off-host backups and restoration; see
   `BACKUP_AND_RESTORE.md`. The automatic local backups run only while the
   application is running and do not by themselves protect against host loss.
5. Create the production administrator through the approved host workflow.
   The source package does not include local accounts or customer data.
   Transferring the existing database, if wanted, requires a separate secure
   migration and verification; do not upload `instance/` into source control.
6. Test actual email OTP delivery, administrator MFA, enquiries, ratings,
   backup/restore, HTTPS, responsive layouts, accessibility and failure cases.
   Review privacy/terms and product claims against the actual business setup.
7. Run the public Website Auditor scan after the approved deployment exists.

## Generic service commands

Install dependencies:

```sh
python -m pip install -r requirements.txt
```

Example ASGI command (the host supplies its listening port):

```sh
python -m uvicorn app:app --host 0.0.0.0 --port "${PORT:-8000}"
```

Configure the host's proxy trust to match the actual proxy. The app's allowed
host list comes from `ELARIS_PUBLIC_URL` at startup. The example command alone
is not a complete or secure production deployment.
