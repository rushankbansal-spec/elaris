ELARIS — EMAIL-CODE SIGN-IN

The site keeps its original visual style. Customers and the admin sign in using
an email address and a one-time code. No website password or SMS sign-in is used.
Supabase Auth and Brevo can be used to deliver and verify those email codes.

START ON WINDOWS
1. Install Node.js 18 or newer and Python 3.11 or newer, and extract the whole ZIP to a normal folder.
2. Run INSTALL_REQUIREMENTS.bat if needed.
3. Set up Supabase and the email templates as explained in SUPABASE_SETUP_GUIDE.txt.
4. Run SETUP_OTP.bat, select option 4 and enter your Supabase Project URL and
   publishable (or legacy anon) key. A secret or service_role key is not needed.
5. Run SETUP_ADMIN.bat if you do not already have an admin account. Enter the
   admin's name and email address; the admin uses a code sent to that address.
6. Run START_ELARIS.bat and open http://127.0.0.1:8000/ on that computer.
   The Windows launchers use the same local Python environment and .env.local
   settings as npm run dev. See README.md for the alternative .env.local setup.

UPDATE AN EXISTING INSTALLATION
Before updating, stop the server and back up the entire instance folder.
Replace app.py, otp_provider.py, create_admin.py, setup_otp.py, templates and
assets with files from this ZIP. Keep the existing instance folder: it contains
accounts, enquiries and provider configuration. On the first start after this
update, existing sessions are signed out, so all users must request a new code.
Do not delete or replace the instance folder. A phone-only account without a
linked email cannot sign in with this email-only version; its records are kept
but it needs a separate account-recovery process to link a verified email.

THE DIFFERENCE BETWEEN SIGN-IN AND SENDING EMAIL
Users enter their email and the code they receive. They do not create a password.
The Brevo SMTP key entered in SUPABASE settings is a private service credential
used by Supabase to send the messages. It is not a password that website users
need. Do not share it. No Supabase secret/service_role key is needed by the app.

WHAT HAPPENS AFTER THE CODE
A new verified email creates a customer account; existing customers return to
their dashboard. An existing administrator's verified email opens the admin
dashboard. Customers can create and see their own enquiries. Admins can see
all enquiries and change their status. Enquiries stay in the website's local
SQLite database; they are not automatically sent by email or moved to Supabase.
Old password hashes for already verified accounts may remain in the database
for compatibility, but the web application does not accept password logins.

SUPABASE AND BREVO
A real Supabase project, publishable key, email provider and numeric email
code templates are not included. Complete SUPABASE_SETUP_GUIDE.txt. Tests use
fake providers; real codes and email delivery must be tested by the owner.
The standalone HTML preview only demonstrates the design, not real sign-in.

PUBLIC LAUNCH
This application runs locally by default. Public deployment requires secure
hosting, HTTPS, a permitted host, secure cookies, production data and backups,
anti-abuse controls and a security review. Verify company/product information
and replace illustrative artwork before launch. Privacy and terms pages require
business and legal review. Run: python -m unittest discover -s tests -v
