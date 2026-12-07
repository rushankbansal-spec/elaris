# ELARIS website — VS Code setup

The original ELARIS design is preserved. This project uses a Python FastAPI
backend, with `npm run dev` as a convenient cross-platform launcher. Email-code
sign-in is implemented for customers and the admin through Supabase Auth.

## 1. Install the tools

Install **Node.js 18 or newer**, **Python 3.11 or newer**, and VS Code. On
Windows, enable **Add Python to PATH** during installation. Node.js and Python
must both be available in your VS Code terminal.

## 2. Open the project

Clone the GitHub repository (or extract the project ZIP). In VS Code choose
**File → Open Folder** and select the folder containing `package.json`.
Open **Terminal → New Terminal**.

## 3. Add your Supabase details

Copy `.env.example` to a new file called `.env.local` in the same folder (or
keep your existing `.env.local`). Open it in VS Code and fill in:

```text
ELARIS_EMAIL_OTP_PROVIDER=supabase
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_PUBLISHABLE_KEY=your-publishable-key
```

Get the actual URL and **publishable key** from your Supabase project's
**Connect** panel. Use a publishable key (`sb_publishable_...`) or legacy anon
key only. **Never put a Supabase secret/service_role key, Brevo SMTP key,
database password or one-time code in this file or a Git repository.**
`.env.local`, `.env` and `instance/` are ignored by Git. Restart the dev server
after changes. The launcher also recognizes `SUPABASE_ANON_KEY` and the common
`VITE_` and `NEXT_PUBLIC_` forms of the URL and public key. `.env.local`
overrides `.env`; existing terminal environment variables take priority. When
both Supabase settings are present, Supabase is selected automatically unless
another `ELARIS_EMAIL_OTP_PROVIDER` is explicitly configured.

If you previously used `SETUP_OTP.bat`, its settings in `instance/` continue to
work when the environment variables are not set. Back up your existing
`instance/` folder before updating, and copy it into this project if you want
existing accounts and enquiries available locally. Never commit it.

## 4. Start the local backend

In the VS Code terminal, run:

```bash
npm run dev
```

On the first run, the launcher creates `.venv` and installs the Python packages
from `requirements.txt`. That first run needs internet access and may take a few
minutes. There are no required npm packages. Leave the terminal running and open
**http://127.0.0.1:8000/**. Use **Ctrl+C** in the terminal to stop it.

If Windows cannot open port 8000, choose another port in PowerShell before starting:

```powershell
$env:ELARIS_PORT = '8010'
npm run dev
```

Then open **http://127.0.0.1:8010/**. The setting lasts for that terminal session.

You can view the site without Supabase settings, but email-code sign-in will be
unavailable until Supabase and email delivery are configured and tested.

## 5. Configure email codes in Supabase

In Supabase Authentication, connect Brevo under **Emails → SMTP Settings**.
The Brevo SMTP key is entered in Supabase, never in website code. Edit **both**
the **Confirm sign up** and **Magic link or OTP** email templates to include
`{{ .Token }}` so they send a code instead of only a link. Email sign-in and
confirmations must be enabled. See `SUPABASE_SETUP_GUIDE.txt` for full steps.

Create an admin account once, using an email address you control:

```bash
npm run setup-admin
```

Customers and the admin sign in using email codes; they don't create a website
password. Brevo recorded delivery of a sign-in email on 7 December 2026; verify
delivery and sign-in again in the hosted environment.

## Administrator authenticator

The public admin dashboard requires both the email code and a code from an
enrolled authenticator app. In a private terminal, using the administrator's
database and Supabase settings, run `npm run setup-admin-mfa`. Enter the existing
admin email and its email code; add the displayed setup key to an authenticator
app, and enter the app's code. Never share the setup key or either code.
After enrollment, run `npm run check-admin-mfa` for a live-provider check of
the local application, using a fresh email code and authenticator code. The
check uses an isolated temporary database and does not test the hosted site.

This flow has automated tests using a simulated provider but must still be
tested end-to-end with the real account. On the staging host set
`ELARIS_PUBLIC_URL` and `ELARIS_ENABLE_ADMIN_MFA=1`, then test the full email
code, authenticator code, dashboard, logout, expiry, and incorrect-code paths.
When the flag is absent, public admin sessions are blocked. Run one application
worker: pending MFA challenges are held in process memory and do not survive a
restart. A lost authenticator needs a separately verified recovery procedure.

## Other commands

```bash
npm test
npm run backup
```

This installs the test dependencies if needed and runs the tests with simulated
email delivery. It does not send real email. No `npm install` is needed.

`npm run backup` uses SQLite's online backup API and checks the resulting file.
By default it writes a new file under `instance/backups/`; pass a different
directory with `npm run backup -- "C:\\path\\to\\private-backups"`. The backup
contains customer data. Store copies privately on separate durable storage.
The application also makes an automatic backup at startup and every 24 hours
while it is running. See `BACKUP_AND_RESTORE.md` for settings, restore testing,
and the required off-device backup and monitoring arrangements. A backup on the
same computer alone does not protect against loss of that computer or disk.

## Optional staff alerts for website enquiries

Website enquiries are saved before an alert is attempted. The admin dashboard
shows whether an alert was sent, failed, or was not configured. The notification
includes the customer's enquiry and contact details, so configure a private
business mailbox and protect access to it.
The dashboard is the authoritative record: SMTP alerts have no automatic retry,
so staff should still check it regularly. An alert failure does not discard the
customer's saved enquiry.

To enable alerts, set these private process environment variables on the host
and restart the application:

```text
ELARIS_NOTIFY_SMTP_HOST=your-smtp-host
ELARIS_NOTIFY_SMTP_PORT=587
ELARIS_NOTIFY_SMTP_USER=your-smtp-username
ELARIS_NOTIFY_SMTP_PASSWORD=your-smtp-password
ELARIS_NOTIFY_FROM=verified-sender@example.com
ELARIS_NOTIFY_TO=staff@example.com
```

Port 587 uses STARTTLS and port 465 uses TLS from connection. Use a verified
sender and a recipient the business controls. Store credentials in your host's
secret manager, not in committed files. This is separate from Supabase's SMTP
configuration for customer sign-in codes; enabling one does not configure the
other. Test alert delivery with an owner-controlled test enquiry after setup.

## Important limits

- Public admin sign-in is blocked unless the MFA feature is enabled and the
  server has verified both factors. Real provider enrollment, hosted testing,
  recovery and independent security review are still required before launch.
- The administrator dashboard shows seven-day totals for public page requests,
  404s, server errors and website ratings. Activity totals contain only the
  date and aggregate counts, include bots and repeat visits, and do not provide
  automated alerts or a hosted error-monitoring service.
- The HTML preview is for appearance only; start the backend for real sign-in.
- Users and enquiries remain in local `instance/elaris.sqlite3`. Supabase is
  used to verify email codes, not as the database for enquiries.
- Contact form enquiries appear under **Website enquiries** in the administrator
  dashboard. Email alerts are disabled until the separate optional settings above
  are configured. Configure an administrator, durable storage and backups before
  relying on this feature.
- The first start after an older password/SMS version signs out existing
  sessions. Existing phone-only accounts need a separate email-linking recovery
  process. See `AUDIT_AND_LAUNCH_NOTES.md`.
- This runs only on your computer; public hosting needs HTTPS, proper secrets,
  storage, backups, abuse protection and a security review.

See `LAUNCH_READINESS_REPORT.md` for the verification checklist, test results,
known limitations and production configuration guidance.
