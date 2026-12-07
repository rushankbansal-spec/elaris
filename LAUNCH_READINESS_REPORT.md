# ELARIS correction and launch-readiness report

Date: 3 December 2026. Status: **not ready for public launch**. The existing FastAPI, SQLite and Supabase email-code architecture and visual design have been retained. The corrected copy is `elaris-main` in this workspace; it is separate from the copy in Downloads and the original ZIP. No public deployment or push was performed.

## Identified issues and classification

### Fixed and tested

- The contact form previously only opened an email client. It now validates and stores an enquiry in SQLite, returns a unique reference after a successful transaction, and shows public enquiries to administrators. CSRF checks, a hidden spam field, per-IP rate limiting and repeat-submission handling are included. A database failure reports failure rather than success. No email notification is sent.
- Product links now prefill the message even without JavaScript. The WhatsApp assistant requests relevant details, includes an event choice and a return-to-menu action, and no longer offers unconfirmed sample or custom-label services. It creates a link for the visitor to review; it does not send a message itself.
- The unsupported managing-director designation was replaced by neutral leadership wording. The public address formatting and the privacy explanation of the contact form were corrected. The company, product classification, imagery and other claims remain subject to owner verification below.
- A missing favicon and a site-styled, noindex 404 response were added. The hero image has explicit dimensions and high fetch priority; the existing WebP artwork remains unchanged. CSS and JavaScript URLs were versioned to avoid stale cached files; the spam field is visually hidden.
- With a validated HTTPS `ELARIS_PUBLIC_URL`, public pages have canonical and social metadata, the homepage has minimal organisation structured data, cookies are marked Secure, and the public hostname is added to the trusted-host list. CSRF origin checks use the configured public origin. Without an approved public URL the site remains noindex and does not publish a sitemap.
- Supabase's `otp_expired` 403 is treated as an invalid or expired code instead of a service outage. HTTP error responses are closed after use. No passwords or OTPs are logged.

### Fixed but awaiting external verification

- Real Supabase/Brevo email delivery and the full code-sign-in flow need a new owner-controlled mailbox test. The recent Brevo log reported that its configured sender was invalid; Supabase accepted the request, but Brevo rejected the message. A later verification attempt was reported as invalid or expired. These are not proof that delivery now works.
- Public enquiry storage is operational locally, but delivery to staff depends on a configured administrator checking the dashboard and on persistent, backed-up storage. Email notification and operational monitoring are not configured.
- The standalone `ELARIS_Client_Preview_Updated.html` in the workspace is an offline, preview-only copy. Its account and website enquiry forms remain disabled. It is not a production build and retains embedded images; exact full parity with every production page has not been established.

### Requires owner information

- Confirm official legal name, LLPIN, incorporation date, registered address and the precise official role of Sameer Mansuri using company records. The displayed address has not been verified as the registered address.
- Confirm the product classification, FSSAI licence, current regulatory obligations, manufacturing location, treatment and testing procedures, and any applicable certification. Do not add licence numbers or badges without documentation.
- Confirm actual bottle designs, photographs, volumes, packaging, carton quantities, storage guidance and market availability. Existing illustrative imagery visibly says “natural mineral water”; obtain approved artwork consistent with the actual product before launch. No images were replaced without approval.
- Confirm phone, WhatsApp destination, contact email, service coverage, delivery terms, product-specific enquiries, custom labels and sample availability. No prices, specifications or service promises were invented.
- Review the privacy and terms drafts with the owner and a legal adviser, including collection, access, retention, deletion, hosting and third-party processing.

### Requires external configuration

- Verify the desired ELARIS sender in Brevo and configure the exact same sender address in Supabase. The Brevo log showed `elarisfoodandbeverages@gmail.com` rejected as invalid; the website contact address is `elarisfoodsandbeverages@gmail.com` (note the spelling). The owner must choose and verify the correct address. An authenticated domain owned by the company is recommended for production deliverability.
- Check both Supabase **Confirm sign up** and **Magic link or OTP** templates include `{{ .Token }}` for numeric-code delivery, and check SMTP rate limits. The app implements email OTP, not a magic-link callback. Never put Brevo SMTP credentials or Supabase secret/service-role keys in frontend files.
- Set `ELARIS_PUBLIC_URL` to the final HTTPS origin and configure the reverse proxy and trusted forwarding correctly. Provision encrypted persistent storage, access controls, backups, monitoring and recovery for SQLite. Confirm an administrator can sign in and review both dashboard and public enquiries.
- The application stores customer data in SQLite, not Supabase tables; Supabase Row Level Security does not protect this database. If a future migration introduces Supabase tables, implement and test appropriate RLS then.
- Perform independent security, privacy, accessibility and operational reviews; add production-grade shared rate limiting and abuse controls suitable for the real deployment. The current local rate limits are SQLite-backed and have not been load-tested across a production topology.

### Requires approval

- Public deployment or pushing to the main production branch requires the owner's explicit approval. Significant visual changes and replacement of product photography also require approval.

## Authentication testing

- `npm test`: 27 Python tests and one Node settings test passed. Tests use fake email providers and an isolated temporary database. They cover email-only login/signup, incorrect and expired codes, attempt limits, CSRF, admin identity, session invalidation, logout and dashboard isolation.
- Actual external email delivery, customer inbox placement, provider templates, a fresh live code and production proxy/cookie configuration were not verified end to end. Magic-link sign-in is not implemented or tested.

## Enquiry testing

- Automated tests cover valid storage, validation, replay, rate limits, escaping in the admin view, CSRF rejection and a simulated database failure. A browser submission with synthetic data succeeded against a separate local test database and displayed a reference.
- A bulk WhatsApp enquiry was composed in the browser; the correctly encoded WhatsApp URL was inspected without opening it or sending a message. Other assistant paths were not exhaustively exercised in a real WhatsApp client.

## Visual and responsive testing

- Captured 26 before and 26 after full-page browser screenshots in the browser session, covering 13 public/account pages at 375 and 1440 CSS pixels. The supplied standalone reference and representative homepage/contact screenshots were visually inspected; the contact comparison caught and led to a fix for a visible spam field. These session screenshots were not saved as permanent files and a complete pixel-by-pixel comparison of every page has not been performed.
- Checked the 13 pages at widths 320, 375, 390, 768, 1024, 1440 and 1920 CSS pixels: the browser checks reported no document-level horizontal overflow or broken images already loaded at the time of inspection. This does not establish full accessibility, absence of clipping, or lazy-image loading at every scroll position. Keyboard, screen-reader and colour-contrast audits remain open.
- At 320 pixels the mobile navigation opened and closed with Escape in a browser spot check.

## Performance measurements

These are file-size measurements, not Lighthouse scores or real-user performance metrics:

| Measurement | Before | After |
| --- | ---: | ---: |
| Standalone preview | 18,037,101 bytes | 18,036,289 bytes |
| Production homepage HTML template | 8,685 bytes | 8,761 bytes |
| Listed homepage CSS, JS and six WebP assets, uncompressed on disk | 1,295,260 bytes | 1,294,755 bytes |

The production project already had separate WebP files before this work. The standalone preview intentionally remains self-contained and embeds images. Browser caching, compression, actual image loads and lazy loading mean the asset total is not the initial transferred page weight. Lighthouse scores, LCP, CLS and INP were not measured and must be checked on the final deployed environment; the requested targets are not claimed as met.

## Security and privacy review

- Existing CSRF, origin checks, parameterised database queries, cookie flags and role checks were retained. Public submissions have length and email validation, CSRF, a spam field, duplicate suppression and a basic rate limit. Automated tests verify escaping of submitted data in the admin dashboard.
- This was not an independent penetration test, dependency-vulnerability audit, production load test or legal review. SQLite file access, host filesystem permissions, backups, logging, proxy trust and exposure require review. Session and abuse protections need operational assessment before public use.
- Environment files and `instance/` are excluded from Git by the project `.gitignore`. The source backup excludes `.env`, `.env.local`, `instance/` and `.venv`; preserve and back up the real database and configuration separately using secure owner-controlled procedures.

## Regulatory references

FSSAI's published [testing scheme for packaged drinking water and mineral water](https://fssai.gov.in/docs/whatsnew/advisories-orders/6944f19f64122Scheme%20of%20Testing%20PDW%20MW.pdf) states an effective date of 1 January 2026 and refers to omission of mandatory BIS certification. This does not establish ELARIS's licensing or compliance; obtain current official advice and company documents before publication.

## Local development

Open a terminal in the `elaris-main` folder and run `npm run dev`. The launcher uses Node.js 18+ and Python 3.11+, creates `.venv` and installs dependencies when needed. Open the address printed in the terminal. To select a different local port in PowerShell, set `$env:ELARIS_PORT = '8010'` before starting. Run `npm test` for the simulated-provider suite. Existing `.env.local` and `instance/` were preserved.

## Production deployment guidance

Do not deploy until the open items above are addressed and the owner approves. Use a host with an HTTPS reverse proxy, an exact public hostname, securely managed process environment and persistent private storage. Set `ELARIS_PUBLIC_URL` to the exact HTTPS origin; export `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `ELARIS_EMAIL_OTP_PROVIDER=supabase` and `ELARIS_DATA_DIR` to the process environment. The direct Python/Uvicorn command does not itself load `.env.local`; that loading is provided by the Node launcher. Run Uvicorn behind the proxy and trust forwarded headers only from that known proxy, never from the public Internet. Configure the proxy to send the correct Host and HTTPS scheme. Verify secure cookies, same-origin POSTs, hostname rejection, backups and restoration on the actual host. Configure a durable storage and concurrency strategy appropriate for SQLite, or plan a separately reviewed migration.

## Modified files

- `app.py`, `otp_provider.py`, `scripts/settings.mjs`, `assets/site.js`, `assets/styles.css`.
- `templates/business.html`, `company.html`, `contact.html`, `dashboard.html`, `dealership.html`, `faq.html`, `home.html`, `login.html`, `otp_request.html`, `otp_verify.html`, `owner.html`, `privacy.html`, `quality.html`, `signup.html`, `terms.html`, `water.html`.
- `tests/test_public_site.py`, `README.md` and this report. Earlier in the session, the Windows launchers, `package.json`, `scripts/run.mjs` and `tests/test_supabase.py` were also adjusted.
- Workspace artifacts: `elaris-source-before-corrections.zip`, `ELARIS_Client_Preview_Updated.html`, the original preview copy in `audit-reference/`, and the small preview/content scripts. The source backup was created before this correction pass; it is not a backup of runtime data or secrets.
