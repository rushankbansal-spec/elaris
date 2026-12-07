import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import app as site


class WebsiteMetricsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patches = [
            patch.object(site, 'DATA_DIR', Path(self.temp.name)),
            patch.object(site, 'DB_PATH', Path(self.temp.name) / 'elaris.sqlite3'),
            patch.dict('os.environ', {'ELARIS_AUTO_BACKUP': '0'}),
        ]
        for p in self.patches:
            p.start()
        self.client = TestClient(site.app, base_url='http://localhost', raise_server_exceptions=False)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in reversed(self.patches):
            p.stop()
        self.temp.cleanup()

    def test_counts_only_aggregates_and_no_request_identifiers(self):
        self.assertEqual(self.client.get('/?private=secret').status_code, 200)
        self.assertEqual(self.client.get('/water').status_code, 200)
        self.assertEqual(self.client.get('/not-a-page?email=private').status_code, 404)
        with site.connect() as db:
            columns = {r['name'] for r in db.execute('PRAGMA table_info(website_daily_metrics)')}
            self.assertEqual(columns, {'day', 'page_views', 'not_found', 'server_errors'})
            row = db.execute('SELECT * FROM website_daily_metrics').fetchone()
            self.assertEqual((row['page_views'], row['not_found'], row['server_errors']), (2, 1, 0))

    def test_error_counts_and_metrics_failure_does_not_break_website(self):
        with patch.object(site, 'render', side_effect=RuntimeError('private diagnostic')):
            self.assertEqual(self.client.get('/').status_code, 500)
        with site.connect() as db:
            row = db.execute('SELECT server_errors FROM website_daily_metrics').fetchone()
            self.assertEqual(row[0], 1)
        with patch.object(site, 'record_website_metric', side_effect=RuntimeError('simulated failure')):
            self.assertEqual(self.client.get('/').status_code, 200)

    def test_only_admin_dashboard_displays_the_summary(self):
        self.client.get('/')
        with site.connect() as db:
            admin_id = db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)").lastrowid
            user_id = db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Buyer','buyer@example.com','customer',0)").lastrowid
        for user_id_value, expected in [(admin_id, True), (user_id, False)]:
            response = site.Response()
            site.new_session(response, user_id_value)
            cookie = response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1]
            self.client.cookies.set(site.COOKIE_NAME, cookie)
            self.assertEqual('Website activity' in self.client.get('/dashboard').text, expected)
        self.client.cookies.clear()
        self.assertEqual(self.client.get('/dashboard', follow_redirects=False).status_code, 303)


if __name__ == '__main__':
    unittest.main()
