import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { loadSettings } from './settings.mjs';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
process.chdir(root);
const command = process.argv[2] || 'dev';
if (!['dev', 'setup', 'setup-admin', 'setup-admin-mfa', 'check-admin-mfa', 'backup', 'test'].includes(command)) {
  console.error('Unknown command. Use npm run dev, setup, setup-admin, setup-admin-mfa, check-admin-mfa, backup, or test.');
  process.exit(1);
}

// Existing process environment wins; .env.local overrides .env.
Object.assign(process.env, loadSettings(root, process.env));

const windows = process.platform === 'win32';
const venv = join(root, '.venv');
const python = windows ? join(venv, 'Scripts', 'python.exe') : join(venv, 'bin', 'python');
function runSync(program, args) {
  const result = spawnSync(program, args, { cwd: root, stdio: 'inherit', env: process.env });
  if (result.error) { console.error(`Could not run ${program}: ${result.error.message}`); process.exit(1); }
  if (result.status !== 0) process.exit(result.status ?? 1);
}
function findPython() {
  const candidates = windows ? [['py', ['-3']], ['python', []]] : [['python3', []], ['python', []]];
  for (const [program, args] of candidates) {
    const check = spawnSync(program, [...args, '-c', 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)'], { stdio: 'ignore' });
    if (!check.error && check.status === 0) return [program, args];
  }
  console.error('Python 3.11 or newer was not found. Install Python and make sure it is available in your terminal.');
  process.exit(1);
}
if (!existsSync(python)) {
  const [program, args] = findPython();
  console.log('Creating a local Python environment in .venv ...');
  runSync(program, [...args, '-m', 'venv', venv]);
}
const requirements = command === 'test' ? 'requirements-test.txt' : 'requirements.txt';
const marker = join(venv, `.elaris-${command === 'test' ? 'test-' : ''}requirements.sha256`);
const digest = createHash('sha256').update(readFileSync(join(root, 'requirements.txt')))
  .update(command === 'test' ? readFileSync(join(root, requirements)) : '').digest('hex');
const imports = command === 'test' ? 'import fastapi, uvicorn, bcrypt, httpx, supabase_auth' : 'import fastapi, uvicorn, bcrypt, supabase_auth';
const check = spawnSync(python, ['-c', imports], { stdio: 'ignore', cwd: root });
if (!existsSync(marker) || readFileSync(marker, 'utf8').trim() !== digest || check.status !== 0) {
  console.log(`Installing Python dependencies from ${requirements} ...`);
  runSync(python, ['-m', 'pip', 'install', '-r', requirements]);
  writeFileSync(marker, digest + '\n');
}
if (command === 'setup') {
  console.log('ELARIS dependencies are ready.');
} else if (command === 'test') {
  runSync(process.execPath, ['--test', 'tests/settings.test.mjs', 'tests/hero-slideshow.test.mjs', 'tests/form-progress.test.mjs', 'tests/rating-popup.test.mjs']);
  // Tests use temporary databases and must not write to a real backup location.
  process.env.ELARIS_AUTO_BACKUP = '0';
  runSync(python, ['-m', 'unittest', 'discover', '-s', 'tests', '-v']);
} else if (command === 'setup-admin') {
  runSync(python, ['create_admin.py']);
} else if (command === 'setup-admin-mfa') {
  runSync(python, ['setup_admin_mfa.py']);
} else if (command === 'check-admin-mfa') {
  runSync(python, ['-m', 'scripts.check_admin_mfa_live']);
} else if (command === 'backup') {
  runSync(python, ['backup_db.py', ...process.argv.slice(3)]);
} else {
  const port = process.env.ELARIS_PORT || '8000';
  if (!/^\d+$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
    console.error('ELARIS_PORT must be a number between 1 and 65535.');
    process.exit(1);
  }
  if (!process.env.SUPABASE_URL || !process.env.SUPABASE_PUBLISHABLE_KEY) {
    console.log('Note: No Supabase URL/key found in .env.local, .env or the environment. See README.md for email sign-in setup.');
  }
  console.log(`Starting ELARIS at http://127.0.0.1:${port}/ (Ctrl+C to stop).`);
  const child = spawn(python, ['-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', port, '--reload'], {
    cwd: root, stdio: 'inherit', env: process.env,
  });
  child.on('error', (error) => { console.error(`Could not start the server: ${error.message}`); process.exitCode = 1; });
  child.on('exit', (code, signal) => { if (signal) process.exitCode = 0; else process.exitCode = code ?? 1; });
}
