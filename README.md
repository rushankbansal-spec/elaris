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
password. After configuring SMTP, `.env.local` and the templates, test with an email
you can access. Email delivery has not yet been verified with your project.

## Other commands

```bash
npm test
```

This installs the test dependencies if needed and runs the tests with simulated
email delivery. It does not send real email. No `npm install` is needed.

## Important limits

- The HTML preview is for appearance only; start the backend for real sign-in.
- Users and enquiries remain in local `instance/elaris.sqlite3`. Supabase is
  used to verify email codes, not as the database for enquiries.
- The first start after an older password/SMS version signs out existing
  sessions. Existing phone-only accounts need a separate email-linking recovery
  process. See `AUDIT_AND_LAUNCH_NOTES.md`.
- This runs only on your computer; public hosting needs HTTPS, proper secrets,
  storage, backups, abuse protection and a security review.
