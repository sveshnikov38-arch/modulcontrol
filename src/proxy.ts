/**
 * W16-PERSISTENT-SECURITY: HTTP-level publication guard (§3-B).
 *
 * Fail-closed allowlist for statically served public assets:
 *  - /downloads/* is ALWAYS denied (historical confidential archive location).
 *  - Any request that looks like a static file (has an extension) and is not
 *    on the approved allowlist and is not an internal Next.js path -> 404.
 *  - Path traversal / encoded bypass attempts are normalized and denied.
 *
 * W16.5 (§2): migrated from the deprecated middleware.ts convention to the
 * Next.js 16 proxy.ts convention (exported function `proxy`). Security
 * policies, allowlist and matcher are UNCHANGED; the containment battery
 * (scripts/security/http-containment-battery.sh, 17 vectors) is the
 * before/after equivalence proof. The old middleware implementation was
 * removed only after the battery passed identically on proxy.
 *
 * NOTE (honest scope statement): the platform gateway (Caddy at /app/Caddyfile)
 * is read-only for the application user and only reverse-proxies to this app,
 * so edge-level filtering cannot be added there. This proxy is therefore
 * the effective HTTP enforcement point in front of Next.js static serving.
 */
import { NextResponse } from 'next/server';
import type { NextRequest } from 'next/server';

const PUBLIC_ASSET_ALLOWLIST = new Set([
  '/robots.txt',
  '/logo.svg',
  '/modulcontrol-katalog.xlsx',
  '/favicon.ico',
  '/site.webmanifest',
]);

const INTERNAL_PREFIXES = ['/api/', '/_next/'];

function deny404() {
  return new NextResponse(null, { status: 404, statusText: 'Not Found' });
}

export function proxy(req: NextRequest) {
  let pathname: string;
  try {
    pathname = decodeURIComponent(req.nextUrl.pathname);
  } catch {
    return deny404(); // malformed encoding
  }
  if (pathname.includes('\0') || pathname.includes('..')) return deny404();
  // collapse duplicate slashes and dot segments defensively
  pathname = pathname.replace(/\/{2,}/g, '/');

  // Historical confidential archive location: hard-deny everything under /downloads
  if (pathname === '/downloads' || pathname.startsWith('/downloads/')) {
    return deny404();
  }

  // Only constrain requests that could be served as static public assets
  const isInternal = INTERNAL_PREFIXES.some((p) => pathname.startsWith(p));
  const hasExtension = /\.[a-z0-9]{1,8}$/i.test(pathname);
  if (!isInternal && hasExtension && !PUBLIC_ASSET_ALLOWLIST.has(pathname)) {
    return deny404();
  }

  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!_next/static|_next/image).*)'],
};
