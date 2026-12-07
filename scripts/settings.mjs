import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';

// Read recognised settings. Do not execute the files or log their contents.
const names = {
  ELARIS_EMAIL_OTP_PROVIDER: 'ELARIS_EMAIL_OTP_PROVIDER',
  ELARIS_PUBLIC_URL: 'ELARIS_PUBLIC_URL',
  ELARIS_SECURE_COOKIES: 'ELARIS_SECURE_COOKIES',
  ELARIS_ENABLE_ADMIN_MFA: 'ELARIS_ENABLE_ADMIN_MFA',
  ELARIS_PORT: 'ELARIS_PORT',
  ELARIS_DATA_DIR: 'ELARIS_DATA_DIR',
  ELARIS_AUTO_BACKUP: 'ELARIS_AUTO_BACKUP',
  ELARIS_BACKUP_DIR: 'ELARIS_BACKUP_DIR',
  ELARIS_BACKUP_INTERVAL_SECONDS: 'ELARIS_BACKUP_INTERVAL_SECONDS',
  ELARIS_NOTIFY_SMTP_HOST: 'ELARIS_NOTIFY_SMTP_HOST',
  ELARIS_NOTIFY_SMTP_PORT: 'ELARIS_NOTIFY_SMTP_PORT',
  ELARIS_NOTIFY_SMTP_USER: 'ELARIS_NOTIFY_SMTP_USER',
  ELARIS_NOTIFY_SMTP_PASSWORD: 'ELARIS_NOTIFY_SMTP_PASSWORD',
  ELARIS_NOTIFY_FROM: 'ELARIS_NOTIFY_FROM',
  ELARIS_NOTIFY_TO: 'ELARIS_NOTIFY_TO',
  SUPABASE_URL: 'SUPABASE_URL',
  SUPABASE_PUBLISHABLE_KEY: 'SUPABASE_PUBLISHABLE_KEY',
  SUPABASE_ANON_KEY: 'SUPABASE_PUBLISHABLE_KEY',
  VITE_SUPABASE_URL: 'SUPABASE_URL',
  VITE_SUPABASE_ANON_KEY: 'SUPABASE_PUBLISHABLE_KEY',
  VITE_SUPABASE_PUBLISHABLE_KEY: 'SUPABASE_PUBLISHABLE_KEY',
  NEXT_PUBLIC_SUPABASE_URL: 'SUPABASE_URL',
  NEXT_PUBLIC_SUPABASE_ANON_KEY: 'SUPABASE_PUBLISHABLE_KEY',
  NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: 'SUPABASE_PUBLISHABLE_KEY',
};

export function loadSettings(root, environment = {}) {
  const values = {};
  for (const filename of ['.env', '.env.local']) {
    const path = join(root, filename);
    if (!existsSync(path)) continue;
    for (const [index, source] of readFileSync(path, 'utf8').split(/\r?\n/).entries()) {
      const line = source.trim();
      if (!line || line.startsWith('#')) continue;
      const match = line.match(/^(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*)$/);
      if (!match) throw new Error(`Invalid ${filename} entry on line ${index + 1}.`);
      const name = names[match[1]];
      if (!name) continue;
      let value = match[2].trim();
      if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
      if (value) values[name] = value;
    }
  }
  // Alternate Supabase variable names from the process environment must also
  // take precedence over values in either settings file. Canonical process
  // variables win when both forms are present.
  const environmentAliases = new Set();
  for (const [alias, name] of Object.entries(names)) {
    if (alias !== name && environment[alias] !== undefined &&
        environment[name] === undefined && !environmentAliases.has(name)) {
      values[name] = environment[alias];
      environmentAliases.add(name);
    }
  }
  for (const name of new Set(Object.values(names))) {
    if (environment[name] !== undefined) values[name] = environment[name];
  }
  if (!values.ELARIS_EMAIL_OTP_PROVIDER && values.SUPABASE_URL && values.SUPABASE_PUBLISHABLE_KEY) {
    values.ELARIS_EMAIL_OTP_PROVIDER = 'supabase';
  }
  return values;
}
