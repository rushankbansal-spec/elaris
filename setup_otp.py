from getpass import getpass
import json
import os
from pathlib import Path
import re
import secrets
from otp_provider import OTPUnavailable, validate_supabase_config

root = Path(__file__).resolve().parent
data_dir = Path(os.environ.get('ELARIS_DATA_DIR', str(root / 'instance'))).resolve()
target = data_dir / 'otp_config.json'
values = {}
if target.exists():
    try:
        values = json.loads(target.read_text(encoding='utf-8'))
        if not isinstance(values, dict):
            raise ValueError('Invalid configuration')
    except (OSError, ValueError):
        raise SystemExit('Existing configuration could not be read. No changes were made.')

print('ELARIS OTP setup. Keep all keys and passwords private.')
print('1. Email OTP using Brevo SMTP (free plan available)')
print('4. Email OTP using Supabase Auth')
choice = input('Choose 1 or 4: ').strip()
if choice == '1':
    user = input('Brevo SMTP login: ').strip()
    sender = input('Verified sender email address: ').strip()
    password = getpass('Brevo SMTP key (hidden): ').strip()
    if not user or not password or not re.fullmatch(r'[^@\s]{1,64}@[^@\s]{1,185}\.[^@\s]{2,}', sender):
        raise SystemExit('Invalid details. No changes were made.')
    values.update({'email_provider': 'smtp', 'smtp_host': 'smtp-relay.brevo.com', 'smtp_port': 587,
                   'smtp_user': user, 'smtp_password': password, 'smtp_from': sender})
elif choice == '4':
    url = input('Supabase Project URL (https://...supabase.co): ').strip()
    key = input('Supabase publishable key (or legacy anon key): ').strip()
    try:
        url, key = validate_supabase_config(url, key)
    except OTPUnavailable:
        raise SystemExit('Invalid project URL or public key. Never use a secret or service_role key. No changes were made.')
    values.update({'email_provider': 'supabase', 'supabase_url': url, 'supabase_publishable_key': key})
else:
    raise SystemExit('No changes were made.')

data_dir.mkdir(parents=True, exist_ok=True)
temporary = data_dir / ('otp-config-' + secrets.token_hex(8) + '.tmp')
try:
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as output:
        json.dump(values, output)
    os.replace(temporary, target)
finally:
    if temporary.exists():
        temporary.unlink()
print('Saved. Restart ELARIS. Never share the configuration file or keys.')
