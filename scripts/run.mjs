import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
process.chdir(root);
const command = process.argv[2] || 'dev';
if (!['dev', 'setup-admin', 'test'].includes(command)) {
  console.error('Unknown command. Use npm run dev, npm run setup-admin, or npm test.');
  process.exit(1);
}

// Only these non-secret public configuration fields are read from .env. Existing
// environment variables take precedence. Never parse .env as executable shell.
const allowedKeys = new Set(['ELARIS_EMAIL_OTP_PROVIDER', 'SUPABASE_URL', 'SUPABASE_PUBLISHABLE_KEY']);
if (existsSync(join(root, '.env'))) {
  for (const [index, source] of readFileSync(join(root, '.env'), 'utf8').split(/\r?\n/).entries()) {
    const line = source.trim();
    if (!line || line.startsWith('#')) continue;
    const match = line.match(/^([A-Z][A-Z0-9_]*)\s*=\s*(.*)$/);
    if (!match || !allowedKeys.has(match[1])) {
      console.error(`Invalid or unsupported .env entry on line ${index + 1}. See .env.example.`);
      process.exit(1);
    }
    let value = match[2].trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) value = value.slice(1, -1);
    if (value && process.env[match[1]] === undefined) process.env[match[1]] = value;
  }
}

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
const imports = command === 'test' ? 'import fastapi, uvicorn, bcrypt, httpx' : 'import fastapi, uvicorn, bcrypt';
const check = spawnSync(python, ['-c', imports], { stdio: 'ignore', cwd: root });
if (!existsSync(marker) || readFileSync(marker, 'utf8').trim() !== digest || check.status !== 0) {
  console.log(`Installing Python dependencies from ${requirements} ...`);
  runSync(python, ['-m', 'pip', 'install', '-r', requirements]);
  writeFileSync(marker, digest + '\n');
}
if (command === 'test') {
  runSync(python, ['-m', 'unittest', 'discover', '-s', 'tests', '-v']);
} else if (command === 'setup-admin') {
  runSync(python, ['create_admin.py']);
} else {
  if (!process.env.SUPABASE_URL || !process.env.SUPABASE_PUBLISHABLE_KEY) {
    console.log('Note: No Supabase URL/key found in .env or environment. Email sign-in needs configuration in .env or via SETUP_OTP.bat.');
  }
  console.log('Starting ELARIS at http://127.0.0.1:8000/ (Ctrl+C to stop).');
  const child = spawn(python, ['-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', '8000', '--reload'], {
    cwd: root, stdio: 'inherit', env: process.env,
  });
  child.on('error', (error) => { console.error(`Could not start the server: ${error.message}`); process.exitCode = 1; });
  child.on('exit', (code, signal) => { if (signal) process.exitCode = 0; else process.exitCode = code ?? 1; });
}
