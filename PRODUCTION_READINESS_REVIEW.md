# ELARIS production readiness review

Reviewed 7 December 2026. Scope: local ELARIS FastAPI application, its SQLite
database, templates, assets, setup scripts and standalone HTML preview. This is
not a public Website Auditor report or a guarantee that the site has no errors.

## Checklist

| Requirement | Status | What applies to ELARIS |
|---|---|---|
| Login, logout and email verification | Already present; live test needed | Supabase email OTP verifies the address; the website creates a server-side session and invalidates it on logout. Automated tests simulate the provider. Actual inbox delivery was not tested. |
| Password reset | Not applicable | The current site uses email codes and has no active password sign-in or password-reset flow. Legacy password endpoints reject password use or redirect to sign-in. |
| Customer account deletion | Implemented | Signed-in customers can confirm deletion. The local account, linked sessions, account enquiries and signed-in ratings are removed from the active database. Separate website-form enquiries, backups and the provider's identity are not automatically removed. |
| Loading, empty, success and error states | Improved | Added form sending feedback, back-navigation recovery and accessible rating confirmation. Existing dashboards and forms provide empty and error messages. Complete visual and assistive-technology testing remains needed. |
| Field-specific validation | Already present and improved | Inputs use native required/email constraints; server handlers validate field content. Mobile phone and PIN input hints were added. |
| Responsive mobile layouts | Already present; visual verification needed | Responsive CSS exists. No current full device or screen-reader audit was performed. |
| Branded 404 | Already present | Missing pages show a branded page with a route home. Missing local links/assets were checked by automated tests; intentional missing pages continue to return 404. |
| Privacy and terms | Present; owner/legal review needed | Privacy text now describes the actual forms, assistant, ratings, daily activity counts, cookies and deletion limits. Both documents need review against final hosting, providers, retention and applicable requirements. |
| Analytics | Implemented, basic | The admin dashboard displays seven-day totals of public page requests, 404s and server errors. Daily aggregates do not store request identifiers, paths, query strings or form data. Counts include repeat visits and bots; they are not unique visitors. |
| Error tracking | Partially implemented | Server-error totals and application logs are available locally. Hosted error reporting, alerts and on-call monitoring require an operator-selected service and configuration. |
| Onboarding | Already present | The signup page explains email-code verification and the customer account purpose. No separate onboarding sequence was added. |
| Automatic backups and restore | Implemented; deployment setup needed | The running application creates an initial backup and daily snapshots using SQLite's online backup API and an integrity check. It retries failures in an hour, does not run when stopped and does not delete older backups. See BACKUP_AND_RESTORE.md for backup location, off-device storage and tested restoration procedure. |
| API keys and secrets | Already protected in the application | Server credentials are not intentionally embedded in the frontend or HTML preview. Supabase's publishable/anonymous key is intended for client use; privileged keys and SMTP secrets must stay on the server. Verify the final deployment's secret storage. |
| Data authorization and row-level security | Already present for application routes; host review needed | Sessions, roles and customer enquiry ownership are checked server-side; automated tests exercise access denial. SQLite has no Supabase RLS. Supabase is used for OTP verification, not as the website's enquiry database. This is not a penetration test. |
| OTP request and guess limits | Already present; deployment tuning needed | Requests are limited by connection and destination; challenges expire after 10 minutes and allow at most five wrong attempts. Provider errors do not consume a guess. Review reverse-proxy/client-IP configuration and external abuse controls on the chosen host. |
| OTP confidentiality | Already present in checked application code | OTPs are not returned in application responses or deliberately logged. The legacy SMTP fallback verifies a keyed hash; Supabase verifies its own codes. Never put codes or SMTP credentials into logs. |
| Account recovery responses | Not applicable to passwords; provider test needed | There is no password recovery endpoint. Code sign-in uses a common flow; check the chosen provider's real responses and rate limits for enumeration risks. |
| Server-side roles | Already present | Admin routes and actions check the server-side session role. The client cannot grant itself admin rights by supplying an isAdmin flag. |
| Maintained authentication provider | Present with a qualification | The local settings select Supabase for email-code verification. The app retains its own opaque database-backed sessions and also contains a legacy SMTP OTP implementation; use and verify the managed provider for production. |
| Signing secrets, JWT signature/issuer/audience | Not applicable to app sessions | The website uses random opaque session tokens stored as hashes, not signed JWTs. Supabase verifies codes through its server endpoint; its access tokens are discarded rather than decoded and trusted. |
| Secure cookies and logout | Implemented | Cookies are HttpOnly and SameSite=Strict. Secure is enabled for a configured public origin or explicit secure-cookie setting. Logout removes the server-side session. Production must use HTTPS and correct proxy configuration. |
| Refresh token rotation and reuse | Not applicable | The website does not store or use refresh tokens. Supabase access/refresh tokens returned during verification are discarded. |
| Revocation after password reset | Not applicable | There is no active password reset. Account deletion removes linked application sessions. |
| Password-reset links | Not applicable | No active password-reset links are issued. |
| Email change reauthentication | Not currently offered | There is no general account-email change feature. Existing email linking requires a signed-in customer and verification of the address. |
| Admin route protection | Already present | Protected routes check the server-side role; tests cover customer and anonymous denial. There are no default admin credentials; initial admin setup is explicit. |
| Admin MFA | **Not implemented — launch blocker** | Email OTP alone is one factor. A separately enrolled TOTP, security key or equivalent and a compatible managed-provider integration are required. When a public HTTPS origin is configured, admin sign-in and existing admin sessions are blocked until that integration is implemented. Local admin access remains available. This safeguard is not MFA and depends on correct production configuration. |
| OAuth state | Not applicable | The site does not offer an OAuth login flow. |

## Verification

- `npm test` passed 9 JavaScript tests and 58 Python tests, including local
  routes/assets, simulated email-code sign-in, role checks, ratings, account
  deletion, backup startup and restore, activity counting and error cases.
- The desktop HTML preview was rebuilt from the current templates. It is
  non-transactional and cannot sign in, send enquiries or save ratings.
- OSV returned no advisory matches for the 18 installed Python packages in a
  point-in-time query. This is not a complete security assessment.
- Website Auditor rejected the local-only address as an invalid public domain;
  public AI visibility, live crawlability, real performance, HTTPS, external
  headers and deployed 404 checks remain untested.
- Real OTP delivery and enquiry-email notification were not tested. The local
  settings select Supabase; separate staff notification credentials were not
  configured in the inspected settings.

## Before launch

1. Implement and configure a genuine second authentication factor for admins;
   test enrollment, recovery and every admin route.
2. Choose public hosting and an HTTPS domain; configure the public origin,
   secure cookies, trusted proxy/client IP, persistent private storage and
   off-device backups. Test restore and monitoring on that host.
3. Complete Supabase/Brevo sender and template setup, then test real OTP
   delivery. Configure staff email alerts if wanted and send a controlled test.
4. Decide how deletion and retention apply to separate enquiries, provider
   identities and backups; review the privacy notice and terms with the business's
   adviser. Confirm product classification, claims and approved images.
5. Choose any hosted error-monitoring and alerting service, conduct mobile and
   assistive-technology checks, load/security testing, and run Website Auditor
   against the final public domain.
