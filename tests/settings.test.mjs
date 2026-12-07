import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { loadSettings } from '../scripts/settings.mjs';

test('local Supabase settings override .env and enable email auth', () => {
  const dir = mkdtempSync(join(tmpdir(), 'elaris-config-'));
  try {
    writeFileSync(join(dir, '.env'), 'SUPABASE_URL=https://old.example\nSUPABASE_PUBLISHABLE_KEY=old\n');
    writeFileSync(join(dir, '.env.local'), 'VITE_SUPABASE_URL=https://new.example\nVITE_SUPABASE_ANON_KEY="public-key"\nOTHER=value\n');
    assert.deepEqual(loadSettings(dir), { SUPABASE_URL: 'https://new.example', SUPABASE_PUBLISHABLE_KEY: 'public-key', ELARIS_EMAIL_OTP_PROVIDER: 'supabase' });
    assert.equal(loadSettings(dir, { SUPABASE_URL: 'https://process.example' }).SUPABASE_URL, 'https://process.example');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('Supabase environment aliases override files while canonical names win', () => {
  const dir = mkdtempSync(join(tmpdir(), 'elaris-config-'));
  try {
    writeFileSync(join(dir, '.env.local'), 'SUPABASE_URL=https://file.example\nSUPABASE_PUBLISHABLE_KEY=file-key\n');
    const alias = loadSettings(dir, {
      VITE_SUPABASE_URL: 'https://process.example',
      SUPABASE_ANON_KEY: 'process-key',
    });
    assert.equal(alias.SUPABASE_URL, 'https://process.example');
    assert.equal(alias.SUPABASE_PUBLISHABLE_KEY, 'process-key');
    assert.equal(alias.ELARIS_EMAIL_OTP_PROVIDER, 'supabase');
    const both = loadSettings(dir, {
      SUPABASE_URL: 'https://canonical.example',
      VITE_SUPABASE_URL: 'https://alias.example',
      SUPABASE_PUBLISHABLE_KEY: 'canonical-key',
      SUPABASE_ANON_KEY: 'alias-key',
    });
    assert.equal(both.SUPABASE_URL, 'https://canonical.example');
    assert.equal(both.SUPABASE_PUBLISHABLE_KEY, 'canonical-key');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test('documented enquiry email alert settings load from .env.local', () => {
  const dir = mkdtempSync(join(tmpdir(), 'elaris-notify-config-'));
  try {
    writeFileSync(join(dir, '.env.local'), [
      'ELARIS_NOTIFY_SMTP_HOST=smtp.example.test',
      'ELARIS_NOTIFY_SMTP_PORT=587',
      'ELARIS_NOTIFY_SMTP_USER=test-user',
      'ELARIS_NOTIFY_SMTP_PASSWORD=test-secret',
      'ELARIS_NOTIFY_FROM=sender@example.test',
      'ELARIS_NOTIFY_TO=team@example.test',
    ].join('\n'));
    const settings = loadSettings(dir, { ELARIS_NOTIFY_TO: 'override@example.test' });
    assert.equal(settings.ELARIS_NOTIFY_SMTP_HOST, 'smtp.example.test');
    assert.equal(settings.ELARIS_NOTIFY_SMTP_PORT, '587');
    assert.equal(settings.ELARIS_NOTIFY_SMTP_USER, 'test-user');
    assert.equal(settings.ELARIS_NOTIFY_SMTP_PASSWORD, 'test-secret');
    assert.equal(settings.ELARIS_NOTIFY_FROM, 'sender@example.test');
    assert.equal(settings.ELARIS_NOTIFY_TO, 'override@example.test');
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
