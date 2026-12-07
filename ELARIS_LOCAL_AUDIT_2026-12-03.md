# ELARIS local website audit

Date: 3 December 2026  
Scope: the local `elaris-main` application at `http://127.0.0.1:8000/`.

## Additional review: 4 December 2026

- Fixed OTP verification so a temporary provider outage does not consume an incorrect-code attempt. Wrong codes are still limited.
- Fixed edited repeat enquiries so the site preserves the changed information and asks for a fresh submission instead of reporting success for an older enquiry. Identical retries remain protected against duplicates.
- Improved keyboard focus in the navigation and enquiry assistant, and added footer space so the bot button does not cover footer links.
- Removed the unverified “natural mineral water” wording from the four generated bottle illustrations used by the website. They remain illustrations; actual approved bottle artwork is still required. The owner-provided sign photograph itself says “premium mineral water” and its product classification should be checked before publication.
- Updated the local virtual environment's pip to 26.3 and pinned it for new setups. The OSV query for the 18 installed Python packages returned no matching advisories after the update; this is a point-in-time dependency check, not a complete security assessment.
- The full automated suite passed: 40 Python tests and one Node test. Tests use isolated data and simulated email providers; real OTP and staff-email delivery were not verified.
- Website Auditor rejected the local-only address, so it could not provide public-site scores, AI visibility, or an external performance report. Production hosting, privacy/terms, confirmed product information and a public-domain audit remain open.

## Follow-up: changes made on 4 December 2026

- The administrator can search website enquiries, browse 20 per page and mark them completed or reopen them. Existing enquiry records are preserved during the database update.
- Customer account enquiries now have a per-account submission limit and repeat-submission protection.
- Optional email alerts can notify staff when a new website enquiry is saved. Alerts are disabled until separate SMTP settings are configured; they do not retry automatically, so the dashboard remains the authoritative record. This feature does not fix or configure Supabase/Brevo OTP emails.
- `npm run backup` creates an integrity-checked SQLite backup. Scheduling, private off-device storage and restoration checks are still required for production.
- The repeated water-page heading was changed and the stylesheet URL was updated so browsers can load the new dashboard styling.
- Verification: 33 Python tests and one Node test passed, including simulated email alerts, repeat submissions, rate limits, dashboard authorization, database migration and backup. Real email delivery and live OTPs were not tested.

The findings below describe the original audit; this follow-up identifies which items have since been addressed. Approved bottle photographs and product classification, TDS, completed legal policies, real email delivery and public-hosting configuration remain open.

## Important limitation

The requested Website Auditor service rejected the private local address as an invalid public domain. Its remote audit and AI-visibility checks therefore could not run. This document is a separate local audit based on source inspection, automated tests and browser checks; it is not a Website Auditor report. No public deployment or code repair was performed as part of this audit. An audit can identify issues but cannot guarantee that every mistake has been found.

## Findings and recommended actions

### 1. One-time email delivery is not confirmed — high priority

The previous launch-readiness investigation recorded a Brevo rejection for an invalid sender, `elarisfoodandbeverages@gmail.com`; the website displays `elarisfoodsandbeverages@gmail.com`. These addresses differ. A subsequent verification was also reported as invalid or expired. The current configuration and actual delivery were not retested by sending an email, so the earlier error may or may not still be present. The automated tests use a simulated provider and cannot establish inbox delivery.

**Action:** Choose and verify the correct ELARIS sender, ensure Supabase uses exactly that address and a valid Brevo SMTP configuration, check the Supabase email templates contain the numeric token, and perform an owner-controlled fresh signup and login test including spam folder and Brevo logs.

Evidence: `LAUNCH_READINESS_REPORT.md`, `app.py` authentication handlers, and `otp_provider.py`.

### 2. Contact enquiries do not generate a staff notification — high priority

Successful website contact forms are stored in the local SQLite database and appear in the administrator dashboard, but this submission path does not send staff an email or other alert. A customer sees a success reference even if nobody is monitoring the dashboard. Whether someone currently checks it is unknown.

**Action:** Establish a named owner and routine for checking enquiries, or implement and test a suitable notification system. Confirm that the administrator can sign in and access the website enquiries list.

Evidence: `app.py`, `contact_submit`, `store_public_enquiry` and `dashboard_content`.

### 3. Bottle artwork contains an unverified product classification — high priority before publication

The three product-card illustrations visibly say “natural mineral water.” The actual product classification and approved label have not been provided or verified. The user requested a photo of the actual bottle; the current assets are illustrations, and the page explicitly says so.

**Action:** Verify the official classification against the product's records, and replace or correct the bottle artwork using approved, accurate bottle photos and label wording.

Evidence: `assets/bottle-200ml.webp`, `assets/bottle-500ml.webp`, `assets/bottle-1l.webp` and `templates/water.html`.

### 4. Privacy and terms pages are unfinished — high priority before publication

Both pages themselves state that their content needs review before launch. The privacy page does not yet describe the final hosting, service providers or retention periods. The terms also need business and legal review.

**Action:** Complete both documents using the actual hosting, data-handling and business arrangements and have the company's adviser review them.

Evidence: `templates/privacy.html` and `templates/terms.html`.

### 5. Enquiries and accounts depend on database durability — high priority for deployment

The application stores customer accounts and enquiries in SQLite. Backup, restoration, access controls, monitoring and durable production storage were not verified. If the database is placed on ephemeral hosting, stored information can be lost on a restart or redeployment; no such loss was observed locally.

**Action:** Choose persistent private storage, restrict access, schedule backups, test restoration and monitor storage and service failures. Verify the deployment architecture and concurrency requirements before launch.

Evidence: database initialization and enquiry writes in `app.py`; deployment notes in `README.md`.

### 6. Production search visibility is not yet configured — deployment requirement

The local configuration has no `ELARIS_PUBLIC_URL`: local pages have `noindex`, `/robots.txt` disallows crawling, and `/sitemap.xml` returns 503 with a configuration message. This is intentional for a local site. If this configuration is carried into a public deployment, search engines will be discouraged from indexing the website.

**Action:** After choosing the final HTTPS domain, set `ELARIS_PUBLIC_URL` to that exact origin and check live canonical URLs, robots directives and the sitemap. Then run the requested Website Auditor scan against the public domain.

Evidence: `app.py`, `public_base_url`, `render`, `robots` and `sitemap`.

### 7. Public enquiry management is limited — medium priority

Public website enquiries are listed for administrators, but there are no status controls, search or pagination for those enquiries. The source reads the entire public enquiry table into memory. The separate account-enquiry list does have status controls. This may make follow-up and dashboard performance harder as enquiries accumulate; a failure at scale was not measured.

**Action:** Add a follow-up status and appropriate search or pagination, and test with realistic enquiry volumes.

Evidence: `app.py`, `dashboard_content`.

### 8. Account enquiry submissions lack the public form's duplicate and rate controls — medium priority

The signed-in customer enquiry endpoint inserts each valid submission and redirects without the public form's repeat-submission handling or rate limit. Repeated submissions can therefore create duplicates; a signed-in account could also generate excessive records. The code contains CSRF and length checks.

**Action:** Add proportionate per-account rate limiting and duplicate handling, then test repeated submissions and error feedback.

Evidence: `app.py`, `add_enquiry` and `store_public_enquiry`.

### 9. Abuse and infrastructure protections need production review — medium priority

Anonymous form-page visits can create database sessions, while public submissions use basic SQLite-backed rate limits. The protections have not been load-tested, and correct client-IP handling depends on the eventual reverse-proxy configuration. Authentication, input validation, CSRF and several security headers are present, but that is not a penetration test.

**Action:** Review traffic limits, proxy trust, storage limits and monitoring for the chosen host; perform a dependency-vulnerability review and independent security testing. Verify HTTPS and transport-security headers on the actual public endpoint.

Evidence: `app.py`, `new_session`, form handlers and security middleware.

### 10. Product information awaits owner confirmation — content required

The TDS section currently explains what TDS means but gives no reading. This is expected: the owner said the value will be supplied later. The actual bottle photographs, product classification, certifications and other specifications also require supporting business records. Do not invent a number or certification.

**Action:** Add the verified TDS reading or range, associated test details where appropriate, and approved product information once the owner provides them.

Evidence: `templates/water.html`, `templates/quality.html`.

### 11. Water page repeats its main heading — low priority

The page introduction and the following section both use “Premium water for everyday use.” This is visible copy duplication.

**Action:** Give the second section a distinct useful heading when the product copy is next edited.

Evidence: `templates/water.html`.

## Checks that passed

- All 13 checked public/account routes returned HTTP 200. Each had one `h1`; the checks found no duplicate IDs, missing form labels, broken local links/fragments or missing referenced local assets.
- Browser checks on those 13 routes at 320, 768 and 1440 CSS pixels found no document-level horizontal overflow or broken images already loaded at inspection time, across 39 page/width combinations. This does not prove all lazy images, clipping, keyboard interactions or accessibility requirements pass.
- The browser reported no console errors in the spot check. The 500 ml product enquiry link prefilled the contact message correctly.
- The water page lists the owner-supplied prices: 200 ml, 48 bottles for ₹240; 500 ml, 24 bottles for ₹240; and 1 litre, 12 bottles for ₹240. There is no 2 litre product card.
- Local automated tests passed: 27 Python tests and one Node test. Tests use an isolated database and simulated email providers, so they do not verify real OTP delivery.
- The tested local response includes Content Security Policy, `X-Frame-Options`, `X-Content-Type-Options` and `Referrer-Policy`; an unauthenticated dashboard request redirects to sign-in. These checks do not establish complete security.

## Not verified

- Public deployment, real-world uptime, DNS, HTTPS, HSTS, proxy settings, backups, monitoring or production environment variables.
- Current Supabase/Brevo sender configuration, delivery, spam placement or end-to-end login using a real code. No OTP was sent as part of this audit.
- Website Auditor scores, AI visibility, search indexing, third-party link availability, real-user performance, Lighthouse metrics or a dependency-vulnerability scan.
- Full screen-reader, keyboard, colour-contrast, penetration, legal, regulatory or load testing. Owner-provided business details and product claims have not been independently verified.
