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
    def test_enquiry_sign_in_returns_to_the_selected_product_form(self):
        next_path = '/contact?product=500+ml'
        login = self.client.get('/login', params={'next': next_path})
        self.assertEqual(hidden(login, 'next'), next_path)
        started = self.client.post('/auth/otp/start', data={
            'csrf': hidden(login, 'csrf'), 'channel': 'email', 'purpose': 'login',
            'destination': 'buyer@example.com', 'next': hidden(login, 'next'),
        })
        self.assertEqual(started.status_code, 200)
        self.assertEqual(hidden(started, 'next'), next_path)
        verification = {
            'csrf': hidden(started, 'csrf'), 'challenge_id': hidden(started, 'challenge_id'),
            'next': hidden(started, 'next'),
        }
        invalid = self.client.post('/auth/otp/check', data={**verification, 'code': '000000'})
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(hidden(invalid, 'next'), next_path)
        verified = self.client.post('/auth/otp/check', data={**verification, 'code': '123456'}, follow_redirects=False)
        self.assertEqual(verified.status_code, 303)
        self.assertEqual(verified.headers['location'], next_path)
        page = self.client.get(next_path)
        self.assertIn('action="/contact"', page.text)
        self.assertIn('I would like to enquire about 500 ml water', page.text)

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
    def test_public_admin_is_blocked_until_a_second_factor_exists(self):
        with site.connect() as db:
            admin_id = db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)").lastrowid
        with patch.dict(os.environ, {'ELARIS_PUBLIC_URL':'https://localhost'}):
            with TestClient(site.app, base_url='https://localhost') as client:
                # A pre-existing privileged session must not bypass the guard.
                response = site.Response()
                csrf = site.new_session(response, admin_id)
                cookie = response.headers['set-cookie'].split(';', 1)[0].split('=', 1)[1]
                client.cookies.set(site.COOKIE_NAME, cookie)
                self.assertEqual(client.get('/dashboard', follow_redirects=False).status_code, 303)
                self.assertEqual(client.post('/dashboard/public-enquiries/1/status',
                    data={'csrf':csrf,'status':'completed'}).status_code, 403)
                client.cookies.clear()
                started = self.send(client, email='admin@example.com', page='/login')
                result = self.verify(client, started)
                self.assertEqual(result.status_code, 400)
                self.assertIn('Admin sign-in is unavailable until multi-factor authentication is configured.', result.text)
                self.assertEqual(client.get('/dashboard', follow_redirects=False).status_code, 303)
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
            'submission_id':hidden(dashboard,'submission_id'),'message':'Need 500 ml bottles'},follow_redirects=False)
        self.client.post('/logout',data={'csrf':hidden(self.client.get('/dashboard'),'csrf')},follow_redirects=False)
        a=self.send(self.client,'second@example.com');self.verify(self.client,a)
        self.assertNotIn('Need 500 ml bottles',self.client.get('/dashboard').text)
        with site.connect() as db:db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Admin','admin@example.com','admin',0)")
        self.client.post('/logout',data={'csrf':hidden(self.client.get('/dashboard'),'csrf')},follow_redirects=False)
        a=self.send(self.client,'admin@example.com',page='/login');self.verify(self.client,a)
        self.assertIn('Need 500 ml bottles',self.client.get('/dashboard').text)

    def test_account_enquiry_replay_and_rate_limit(self):
        started=self.send(self.client); self.verify(self.client,started)
        page=self.client.get('/dashboard')
        values={'csrf':hidden(page,'csrf'),'submission_id':hidden(page,'submission_id'),
                'subject':'Order','message':'Water bottles'}
        self.assertEqual(self.client.post('/dashboard/enquiries',data=values,follow_redirects=False).status_code,303)
        self.assertEqual(self.client.post('/dashboard/enquiries',data=values,follow_redirects=False).status_code,303)
        edited=self.client.post('/dashboard/enquiries',data={**values,'message':'Updated requirements'},follow_redirects=False)
        self.assertEqual(edited.status_code,409)
        self.assertIn('earlier enquiry was already recorded',edited.text)
        self.assertIn('Updated requirements</textarea>',edited.text)
        self.assertNotEqual(hidden(edited,'submission_id'),values['submission_id'])
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM enquiries').fetchone()[0],1)
        for i in range(5):
            page=self.client.get('/dashboard')
            values['submission_id']=hidden(page,'submission_id')
            response=self.client.post('/dashboard/enquiries',data=values,follow_redirects=False)
            self.assertEqual(response.status_code,303 if i < 4 else 429)
        with site.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM enquiries').fetchone()[0],5)

    def test_edited_account_enquiry_can_be_resubmitted_without_losing_text(self):
        started=self.send(self.client); self.verify(self.client,started)
        page=self.client.get('/dashboard')
        values={'csrf':hidden(page,'csrf'),'submission_id':hidden(page,'submission_id'),
                'subject':'Order','message':'Original requirements'}
        self.assertEqual(self.client.post('/dashboard/enquiries',data=values,follow_redirects=False).status_code,303)
        values['message']='Updated <script>requirements</script>'
        edited=self.client.post('/dashboard/enquiries',data=values,follow_redirects=False)
        self.assertEqual(edited.status_code,409)
        self.assertIn('Updated &lt;script&gt;requirements&lt;/script&gt;',edited.text)
        values['submission_id']=hidden(edited,'submission_id')
        self.assertEqual(self.client.post('/dashboard/enquiries',data=values,follow_redirects=False).status_code,303)
        with site.connect() as db:
            self.assertEqual([row['message'] for row in db.execute('SELECT message FROM enquiries ORDER BY id')],
                             ['Original requirements','Updated <script>requirements</script>'])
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

    def test_email_provider_outage_does_not_consume_code_attempts(self):
        started=self.send(self.client)
        self.assertEqual(self.verify(self.client,started,'000000').status_code,400)
        with patch.object(self.provider,'check',side_effect=OTPUnavailable('temporary outage')):
            for _ in range(6):
                self.assertEqual(self.verify(self.client,started).status_code,503)
        with site.connect() as db:
            row=db.execute('SELECT attempts,state FROM otp_challenges').fetchone()
            self.assertEqual((row['attempts'],row['state']),(1,'pending'))
        self.assertEqual(self.verify(self.client,started).headers['location'],'/dashboard')
    def test_admin_bootstrap_needs_only_name_and_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            env=dict(os.environ,ELARIS_DATA_DIR=tmp)
            result=subprocess.run([sys.executable,'create_admin.py'],input='Admin\nadmin@example.com\n',
                text=True,capture_output=True,env=env,check=False)
            self.assertEqual(result.returncode,0,result.stderr)
            db=sqlite3.connect(Path(tmp)/'elaris.sqlite3')
            row=db.execute('SELECT email,role,password_hash FROM users').fetchone();db.close()
            self.assertEqual(row,('admin@example.com','admin',None))

    def test_online_backup_contains_data_without_overwriting_previous_backup(self):
        with site.connect() as db:
            db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Buyer','backup@example.com','customer',0)")
        with tempfile.TemporaryDirectory() as backup_dir:
            with site.connect() as db:
                copy=sqlite3.connect(site.DATA_DIR/'elaris.sqlite3')
                try: db.backup(copy)
                finally: copy.close()
            env=dict(os.environ,ELARIS_DATA_DIR=str(site.DATA_DIR))
            for _ in range(2):
                result=subprocess.run([sys.executable,'backup_db.py',backup_dir],capture_output=True,text=True,env=env,check=False)
                self.assertEqual(result.returncode,0,result.stderr)
            backups=list(Path(backup_dir).glob('*.sqlite3'))
            self.assertEqual(len(backups),2)
            for path in backups:
                db=sqlite3.connect(path)
                try: self.assertEqual(db.execute('SELECT email FROM users').fetchone()[0],'backup@example.com')
                finally: db.close()

    def test_original_legacy_data_retained_sessions_invalidated_once(self):
        with site.connect() as db:
            db.execute("INSERT INTO users(name,email,role,created_at) VALUES('Buyer','old@example.com','customer',0)")
            uid=db.execute('SELECT id FROM users').fetchone()[0]
            db.execute("INSERT INTO enquiries(customer_id,subject,message,status,created_at) VALUES(?, 'Keep','Important','new',0)",(uid,))
            db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES('legacy',?, 'csrf', 9999999999)",(uid,))
            db.execute("DELETE FROM app_flags WHERE name='email_only_v1'")
        site.init_db()
        with site.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE token_hash='legacy'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT message FROM enquiries").fetchone()[0],'Important')
            db.execute("INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES('newsession',?, 'csrf',9999999999)",(uid,))
        site.init_db()
        with site.connect() as db:self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions WHERE token_hash='newsession'").fetchone()[0],1)

if __name__=='__main__': unittest.main()
