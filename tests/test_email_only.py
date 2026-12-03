import os
import re
import sqlite3
import subprocess
import sys
from otp_provider import OTPUnavailable
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
import app as site


def hidden(response, name):
    return re.search(r'name="' + re.escape(name) + r'" value="([^"]+)"', response.text).group(1)


class FakeEmail:
    def __init__(self): self.sent = []
    def start(self, destination, channel):
        assert channel == 'email'
        self.sent.append(destination)
        return 'email-test-' + str(len(self.sent))
    def check(self, sid, code, destination, channel):
        return channel == 'email' and code == '123456' and destination in self.sent


class EmailOnlyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.previous=(site.DATA_DIR,site.DB_PATH,site.otp_provider)
        site.DATA_DIR=Path(self.tmp.name);site.DB_PATH=site.DATA_DIR/'test.sqlite3'
        self.provider=FakeEmail();site.otp_provider=lambda channel: self.provider
        self.client=TestClient(site.app,base_url='http://localhost');self.client.__enter__()
    def tearDown(self):
        self.client.__exit__(None,None,None)
        site.DATA_DIR,site.DB_PATH,site.otp_provider=self.previous
        self.tmp.cleanup()
    def send(self,client,email='buyer@example.com',name='Buyer',page='/signup'):
        form=client.get(page)
        return client.post('/auth/otp/start',data={'csrf':hidden(form,'csrf'),'channel':'email','purpose':'login',
            'destination':email,'name':name},follow_redirects=False)
    def verify(self,client,response,code='123456'):
        return client.post('/auth/otp/check',data={'csrf':hidden(response,'csrf'),
            'challenge_id':hidden(response,'challenge_id'),'code':code},follow_redirects=False)
    def test_forms_have_email_only_and_password_routes_disabled(self):
        for page in ('/login','/signup'):
            response=self.client.get(page)
            self.assertEqual(response.status_code,200)
            self.assertNotIn('type="password"',response.text)
            self.assertNotIn('channel=sms',response.text)
            self.assertIn('name="destination"',response.text)
        self.assertEqual(self.client.post('/login',data={'email':'buyer@example.com','password':'x'}).status_code,405)
        self.assertEqual(self.client.post('/signup',data={}).status_code,405)
        self.assertEqual(self.client.post('/account/password',data={}).status_code,405)
        self.assertEqual(self.client.get('/auth/otp?channel=sms').status_code,400)
    def test_signup_code_wrong_then_correct_and_no_password(self):
        started=self.send(self.client)
        self.assertEqual(started.status_code,200)
        with site.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)
        self.assertEqual(self.verify(self.client,started,'000000').status_code,400)
        self.assertEqual(self.verify(self.client,started).headers['location'],'/dashboard')
        with site.connect() as db:
            row=db.execute('SELECT * FROM users').fetchone()
            self.assertEqual((row['name'],row['email'],row['role'],row['password_hash']),('Buyer','buyer@example.com','customer',None))
        self.assertIn(self.verify(self.client,started).status_code,(400,403))
    def test_existing_admin_uses_own_verified_email(self):
        with site.connect() as db:
            db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)")
        started=self.send(self.client,email='admin@example.com',page='/login')
        self.assertEqual(self.verify(self.client,started,'000000').status_code,400)
        self.assertEqual(self.verify(self.client,started).headers['location'],'/dashboard')
        self.assertIn('ADMIN DASHBOARD',self.client.get('/dashboard').text)
    def test_unknown_email_cannot_become_admin(self):
        started=self.send(self.client,email='new@example.com')
        self.verify(self.client,started)
        self.assertIn('CUSTOMER DASHBOARD',self.client.get('/dashboard').text)
    def test_invalid_csrf_and_sms_and_reset_rejected(self):
        page=self.client.get('/login');csrf=hidden(page,'csrf')
        values={'csrf':'wrong','channel':'email','purpose':'login','destination':'buyer@example.com'}
        self.assertEqual(self.client.post('/auth/otp/start',data=values).status_code,403)
        values.update(csrf=csrf,channel='sms')
        self.assertEqual(self.client.post('/auth/otp/start',data=values).status_code,400)
        values.update(channel='email',purpose='reset')
        self.assertEqual(self.client.post('/auth/otp/start',data=values).status_code,400)
    def test_browser_origin_and_referrer_policy(self):
        page = self.client.get('/login')
        self.assertEqual(page.headers['referrer-policy'], 'same-origin')
        values = {'csrf': hidden(page, 'csrf'), 'channel': 'email', 'purpose': 'login', 'destination': 'buyer@example.com'}
        for origin in ('null', 'http://evil.example'):
            response = self.client.post('/auth/otp/start', data=values, headers={'Origin': origin})
            self.assertEqual(response.status_code, 403)
        response = self.client.post('/auth/otp/start', data=values, headers={'Origin': 'http://localhost'})
        self.assertEqual(response.status_code, 200)
    def test_customer_enquiries_isolated_and_admin_can_review(self):
        a=self.send(self.client);self.verify(self.client,a)
        dashboard=self.client.get('/dashboard')
        self.client.post('/dashboard/enquiries',data={'csrf':hidden(dashboard,'csrf'),'subject':'Order',
            'message':'Need 500 ml bottles'},follow_redirects=False)
        self.client.post('/logout',data={'csrf':hidden(self.client.get('/dashboard'),'csrf')},follow_redirects=False)
        a=self.send(self.client,'second@example.com');self.verify(self.client,a)
        self.assertNotIn('Need 500 ml bottles',self.client.get('/dashboard').text)
        with site.connect() as db:db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)")
        self.client.post('/logout',data={'csrf':hidden(self.client.get('/dashboard'),'csrf')},follow_redirects=False)
        a=self.send(self.client,'admin@example.com',page='/login');self.verify(self.client,a)
        self.assertIn('Need 500 ml bottles',self.client.get('/dashboard').text)
    def test_provider_unavailable_does_not_create_customer(self):
        page=self.client.get('/signup')
        with patch.object(site, 'otp_provider', side_effect=OTPUnavailable('not configured')):
            result=self.client.post('/auth/otp/start',data={'csrf':hidden(page,'csrf'),'channel':'email',
                'purpose':'login','destination':'buyer@example.com','name':'Buyer'})
        self.assertEqual(result.status_code,503)
        with site.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)
    def test_too_many_wrong_codes_prevent_later_success(self):
        started=self.send(self.client)
        for _ in range(5):self.assertEqual(self.verify(self.client,started,'000000').status_code,400)
        self.assertEqual(self.verify(self.client,started).status_code,400)
        with site.connect() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM users').fetchone()[0],0)
    def test_admin_bootstrap_needs_only_name_and_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            env=dict(os.environ,ELARIS_DATA_DIR=tmp)
            result=subprocess.run([sys.executable,'create_admin.py'],input='Admin\nadmin@example.com\n',
                text=True,capture_output=True,env=env,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            db=sqlite3.connect(Path(tmp)/'elaris.sqlite3')
            row=db.execute('SELECT email,role,password_hash FROM users').fetchone();db.close()
            self.assertEqual(row,('admin@example.com','admin',None))

    def test_original_legacy_data_retained_sessions_invalidated_once(self):
        with site.connect() as db:
            db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Buyer','old@example.com','customer',0)")
            uid=db.execute('SELECT id FROM users').fetchone()[0]
            db.execute("INSERT INTO enquiries(customer_id,subject,message,status,created_at) VALUES(?, 'Keep','Important','new',0)",(uid,))
            db.execute("INSERT INTO sessions VALUES('legacy',?, 'csrf', 9999999999)",(uid,))
            db.execute("DELETE FROM app_flags WHERE name='email_only_v1'")
        site.init_db()
        with site.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE token_hash='legacy'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT message FROM enquiries").fetchone()[0],'Important')
            db.execute("INSERT INTO sessions VALUES('newsession',?, 'csrf',9999999999)",(uid,))
        site.init_db()
        with site.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE token_hash='newsession'").fetchone()[0],1)

if __name__=='__main__': unittest.main()
