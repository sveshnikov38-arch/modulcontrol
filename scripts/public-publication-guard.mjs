#!/usr/bin/env node
/**
 * W16-PERSISTENT-SECURITY: fail-closed publication guard (§3-C/§3-D).
 *
 * Modes:
 *   --target public  Startup guard: scans ./public before serving. Fails (exit 1)
 *                    if any file violates the publication policy. Wired into
 *                    `bun run dev` / `bun run start` and .zscripts/dev.sh.
 *   --target build   Build guard: scans ./next build output (incl.
 *                    .next/standalone/public) after build. Wired into
 *                    `bun run build` (runs after the standalone copy step).
 *
 * Policy (fail-closed):
 *   - Explicit allowlist of approved public files.
 *   - Everything else must match a safe static-asset extension.
 *   - Hard-forbidden: archives (.tar/.tar.gz/.tgz/.gz/.zip/.7z/.rar),
 *     git bundles (.bundle/.pack), databases (.db/.sqlite/.sqlite3/.dump/.sql),
 *     secrets (.env*, .pem/.key/.p12/.pfx), documents (.pdf/.csv/.docx/.xlsx/.pptx),
 *     logs, backups; forbidden directory names (downloads/storage/backup*).
 *   - NEVER deletes anything. Only reports and exits non-zero.
 */
import { readdirSync, statSync, readFileSync } from 'node:fs';
import { join, relative, extname, basename, sep } from 'node:path';

const mode = process.argv.includes('--target');
const targetArg = process.argv[process.argv.indexOf('--target') + 1] || 'public';
const cwd = process.cwd();

const PUBLIC_ALLOWLIST = new Set([
  'robots.txt',
  'logo.svg',
  'modulcontrol-katalog.xlsx',
  'favicon.ico',
  'site.webmanifest',
]);

const SAFE_EXT = new Set([
  '.txt', '.svg', '.png', '.jpg', '.jpeg', '.webp', '.gif', '.ico',
  '.xml', '.webmanifest', '.woff', '.woff2', '.ttf', '.otf', '.css', '.map',
]);

const FORBIDDEN_EXT = new Set([
  '.tar', '.tgz', '.gz', '.zip', '.7z', '.rar', '.bz2', '.xz', '.zst',
  '.bundle', '.pack', '.idx',
  '.db', '.sqlite', '.sqlite3', '.dump', '.sql', '.sql.gz',
  '.pem', '.key', '.p12', '.pfx', '.crt',
  '.pdf', '.csv', '.doc', '.docx', '.xlsx', '.pptx', '.xls', '.ppt',
  '.log', '.out', '.bak', '.old', '.orig', '.swp',
]);

const FORBIDDEN_DIR = new Set([
  'downloads', 'storage', 'backup', 'backups', 'dumps', 'archive', 'archives',
]);

function isEnvLike(name) {
  const n = name.toLowerCase();
  return n.startsWith('.env') || n === '.env' || n.includes('.env.');
}

function classify(rootDir, absPath, strict) {
  const rel = relative(rootDir, absPath);
  const parts = rel.split(sep);
  const name = basename(absPath);
  const ext = extname(name).toLowerCase();
  const lower = name.toLowerCase();
  // build mode: blacklist-only (build output legitimately contains .js/.mjs/etc.)
  if (!strict) {
    // docs/** (at any depth, incl. standalone/docs) is intentional project documentation
    if (parts.includes('docs') && ['.csv', '.md', '.tsv'].includes(ext)) return null;
    if (lower.endsWith('.tar.gz') || lower.endsWith('.tar.bz2') || lower.endsWith('.tar.xz') || lower.endsWith('.tar')) {
      return `archive file (.tar*): ${rel}`;
    }
    if (isEnvLike(name)) return `secret file (.env*): ${rel}`;
    for (const p of parts.slice(0, -1)) {
      if (FORBIDDEN_DIR.has(p.toLowerCase())) return `forbidden directory name "${p}": ${rel}`;
      if (p.toLowerCase().startsWith('.git-backup')) return `git backup directory: ${rel}`;
    }
    // W16.5: the explicit PUBLIC_ALLOWLIST also governs the publication scope
    // inside the build output (standalone/<root>/public/**). Next.js copies
    // public/ into standalone itself; an allowlisted asset (e.g.
    // modulcontrol-katalog.xlsx) that is forbidden-by-extension must NOT be
    // flagged when it sits in the public scope — the allowlist is the project's
    // explicit publication policy. Order matters: the forbidden-DIRECTORY check
    // above already won for anything under downloads/storage/backup* — the
    // allowlist only rehabilitates extensions, never directories.
    if (PUBLIC_ALLOWLIST.has(name) && parts.includes('public')) return null;
    if (FORBIDDEN_EXT.has(ext)) return `forbidden extension "${ext}": ${rel}`;
    return null;
  }
  // public mode: strict fail-closed allowlist
  // 1) explicit allowlist wins over everything (exact file or exact rel path)
  if (PUBLIC_ALLOWLIST.has(name) || PUBLIC_ALLOWLIST.has(rel)) return null;
  // 2) double-extension archives
  if (lower.endsWith('.tar.gz') || lower.endsWith('.tar.bz2') || lower.endsWith('.tar.xz') || lower.endsWith('.tar')) {
    return `archive file (.tar*): ${rel}`;
  }
  // 3) secrets
  if (isEnvLike(name)) return `secret file (.env*): ${rel}`;
  // 4) forbidden directory names
  for (const p of parts.slice(0, -1)) {
    if (FORBIDDEN_DIR.has(p.toLowerCase())) return `forbidden directory name "${p}": ${rel}`;
    if (p.toLowerCase().startsWith('.git-backup')) return `git backup directory: ${rel}`;
  }
  // 5) forbidden extensions
  if (FORBIDDEN_EXT.has(ext)) return `forbidden extension "${ext}": ${rel}`;
  // 6) safe static assets
  if (SAFE_EXT.has(ext)) return null;
  // 7) fail-closed: anything else
  return `unknown asset type "${ext || '(no ext)'}" not in allowlist: ${rel}`;
}

function scan(rootDir, label, strict, excludeRelDirs = []) {
  const violations = [];
  const seen = [];
  let exists = true;
  try {
    statSync(rootDir);
  } catch {
    exists = false;
  }
  if (!exists) {
    console.error(`[publication-guard:${label}] target missing: ${rootDir} — treat as violation (fail-closed)`);
    return { violations: ['target missing: ' + rootDir], seen };
  }
  const walk = (dir, strict) => {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      const abs = join(dir, entry.name);
      if (entry.isDirectory()) {
        const relDir = relative(rootDir, abs);
        if (excludeRelDirs.some((x) => relDir === x || relDir.startsWith(x + sep) || relDir.startsWith(x + '/'))) continue;
        seen.push(`dir  ${relative(cwd, abs)}`);
        walk(abs, strict);
      } else if (entry.isFile() || entry.isSymbolicLink()) {
        seen.push(`${entry.isSymbolicLink() ? 'link' : 'file'} ${relative(cwd, abs)}`);
        const v = classify(rootDir, abs, strict);
        if (v) violations.push(v);
      }
    }
  };
  walk(rootDir, strict);
  return { violations, seen };
}

const targets =
  targetArg === 'build'
    ? [
        { dir: join(cwd, '.next'), label: 'build-output(.next)' },
        { dir: join(cwd, '.next', 'standalone', 'public'), label: 'standalone-public' },
      ]
    : [{ dir: join(cwd, 'public'), label: 'public' }];

const allViolations = [];
for (const t of targets) {
  // strict fail-closed allowlist for anything that is a PUBLIC scope
  // (direct public/ scan in public mode, and standalone/public copy in build mode);
  // blacklist-only for the rest of the build output tree
  const strict = targetArg === 'public' || t.label.includes('public');
  const exclude = t.label === 'build-output(.next)' ? ['standalone/public'] : [];
  const { violations } = scan(t.dir, t.label, strict, exclude);
  for (const v of violations) allViolations.push(`[${t.label}] ${v}`);
}

if (allViolations.length > 0) {
  console.error('============================================================');
  console.error('W16 PUBLICATION GUARD — FAIL-CLOSED TRIGGERED');
  console.error('============================================================');
  console.error(`Mode: --target ${targetArg}`);
  console.error('Confidential/forbidden content detected in publication scope.');
  console.error('Serving is REFUSED. Nothing was deleted (manual review required).');
  console.error('------------------------------------------------------------');
  for (const v of allViolations) console.error('  VIOLATION: ' + v);
  console.error('------------------------------------------------------------');
  console.error('Policy: allowlist: ' + [...PUBLIC_ALLOWLIST].join(', '));
  console.error('Action: move offending files OUT of the publication scope to a');
  console.error('closed store (e.g. /home/z/.security-quarantine/), then re-run.');
  console.error('============================================================');
  process.exit(1);
}

console.log(`[publication-guard:${targetArg}] OK — no forbidden content in publication scope.`);
process.exit(0);
