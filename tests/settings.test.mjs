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
