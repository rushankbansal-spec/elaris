# ELARIS database backup and recovery

The running website stores accounts, website and dashboard enquiries, and
website ratings in a SQLite database. By default it is
`instance/elaris.sqlite3` in the project folder. If `ELARIS_DATA_DIR` is
configured, the database is `elaris.sqlite3` in that directory instead.
Supabase verifies sign-in codes; it is not a backup of this database. The
standalone HTML preview does not contain this information.

These instructions describe the existing SQLite setup. Decide who owns the
backup process, how often to run it, how many copies to keep, and who can
access them before using the site for real customers.

## Make a backup

The application also schedules an initial backup and then daily backups while
it is running. Automatic backups default to the database directory's `backups`
subfolder. `ELARIS_BACKUP_DIR` can select another backup folder, and
`ELARIS_BACKUP_INTERVAL_SECONDS` can change the interval. The scheduler
does not run while the application is stopped and does not automatically delete
older backups. Monitor backup success and storage capacity, and arrange a
protected off-device copy: a scheduled file on the same disk is not protection
against loss of that disk or host.

The minimum interval is 3600 seconds. An invalid interval falls back to 24
hours. To disable this worker when an independently managed backup system is
in place, set `ELARIS_AUTO_BACKUP=0`. With multiple application workers,
each worker runs its own scheduler and may create an additional backup. If a
backup fails, the application records an error in its logs and retries in one
hour while it is running.

In a terminal opened in the project folder, run:

```powershell
npm run backup
```

The command prints the new backup's path. It uses SQLite's online backup API
and runs a quick integrity check; it can take a snapshot while the website is
running. Its default destination is the database directory's `backups`
subfolder. To choose another destination, for example a private backup drive:

```powershell
npm run backup -- "C:\PrivateBackups\ELARIS"
```

The folder and filename above are examples. A successful message does not by
itself prove that the backup can be restored or that it is safely stored.
Backups contain customer data. Restrict access using your operating system or
host's controls, store a protected copy separately from the website host, and
follow the retention period the business has approved. Do not put backups,
`instance/`, `.env.local`, secrets or customer information in a public
repository or the downloadable website preview.

## Test a restore without touching the live data

1. Choose a backup file and copy it into a **new, empty test folder** as
   `elaris.sqlite3`. Keep the original backup unchanged. Do not use the live
   database directory as the test folder.
2. Open a **new terminal** in the project folder. Set `ELARIS_DATA_DIR` to
   that test folder and use a different port. For example, replace the path
   below with your own test folder:

   ```powershell
   $env:ELARIS_DATA_DIR = 'C:\PrivateRestoreTest\ELARIS'
   $env:ELARIS_PORT = '8010'
   npm run dev
   ```

3. Open `http://127.0.0.1:8010/`. Check the site starts and, if email
   sign-in is available, use an authorised admin account to check that the
   expected enquiries can be viewed. This is a copy: any changes made during
   the test affect only that copy. An actual sign-in sends a real code.
4. Stop this test server with Ctrl+C. The environment settings above apply to
   that terminal; close it or remove the two variables before starting the
   normal site from the same terminal. Protect and dispose of the test copy
   according to the same rules as the backup.

## Recover the live database

Restoring replaces the current database with the selected earlier snapshot;
changes made after that backup will not be present in the restored database.
Plan recovery for the actual hosting environment and notify the site's operator
before proceeding.

1. Stop the application and all other processes using its database. Identify
   the actual database directory from the running service's
   `ELARIS_DATA_DIR`, if set, rather than assuming it is `instance/`.
2. Preserve a protected copy of the current database and any accompanying
   SQLite journal, WAL or SHM files, even if the database appears damaged.
   Keep this recovery copy separate from the selected backup.
3. Restore a **copy** of the selected, previously tested backup as
   `elaris.sqlite3` in the actual database directory. If SQLite journal,
   WAL or SHM files are present, have the operator handle them consistently
   with the stopped database before restarting; do not mix old sidecar files
   with a restored snapshot.
4. Start the application, verify its logs and access, and confirm that expected
   accounts and enquiries are present. Record the backup used and the recovery
   time. Review sessions and access after recovery; a restored database may
   contain older session records.

These steps do not replace host-specific recovery, access-control, encryption,
off-site backup, monitoring or retention arrangements. Test the recovery
procedure on the chosen production host before relying on it.
