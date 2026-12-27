/// <reference types="@sveltejs/kit" />
/// <reference no-default-lib="true"/>
/// <reference lib="esnext" />
/// <reference lib="webworker" />
// The board's shell, held on this device (self threads/ios-app, the split): the phone opens on the last board with
// no network, then syncs. Only a signed-in cloud board registers it (board/shell.ts), so a landing visitor holds
// nothing. It holds the board page `/` and the hashed files that page loads, in a cache named for this build. It never
// answers for `/v1/` (the board keeps its own parts, board/cache.ts), a write, or another host.
// `/` comes from the cache at once and is fetched again behind it; a new build installs itself and drops the old
// shell, and the board's own `update` mark still says when a newer page is on the server.
// To take it off every browser: ship a worker whose install calls `self.registration.unregister()`.
import { version } from '$service-worker';

const sw = self as unknown as ServiceWorkerGlobalScope;
const SHELL = `shell-${version}`;
const DOC = '/';
const IMMUTABLE = '/_app/immutable/';

// The hashed files a page names: its entry imports and modulepreloads, written `./_app/immutable/…`.
const named = (html: string) =>
	[...new Set(html.match(/_app\/immutable\/[^"'`\s)]+/g) ?? [])].map((p) => '/' + p);

async function hold(cache: Cache, paths: string[]): Promise<boolean> {
	const held = await Promise.all(
		paths.map(async (path) => {
			try {
				if (await cache.match(path)) return true;
				const response = await fetch(path);
				if (!response.ok) return false;
				await cache.put(path, response);
				return true;
			} catch {
				return false;
			}
		})
	);
	return held.every(Boolean);
}

sw.addEventListener('install', (event) => {
	event.waitUntil(
		(async () => {
			// No page, no new shell: a failed fetch fails the install, and the shell already held stays in charge.
			const r = await fetch(DOC, { cache: 'no-store' });
			if (!r.ok || r.redirected) throw new Error(`the board page answered ${r.status}`);
			const cache = await caches.open(SHELL);
			if (!(await hold(cache, named(await r.clone().text())))) {
				throw new Error('the board page has missing assets');
			}
			await cache.put(DOC, r);
			await sw.skipWaiting();
		})()
	);
});

sw.addEventListener('activate', (event) => {
	event.waitUntil(
		(async () => {
			for (const key of await caches.keys())
				if (key.startsWith('shell-') && key !== SHELL) await caches.delete(key);
			await sw.clients.claim();
		})()
	);
});

// The board names what it loaded before this worker held the page: lazy chunks are held here, not only the first ones.
sw.addEventListener('message', (event) => {
	const warm = (event.data as { warm?: unknown } | null)?.warm;
	if (!Array.isArray(warm)) return;
	const paths = warm.filter((p): p is string => typeof p === 'string' && p.startsWith(IMMUTABLE));
	event.waitUntil(caches.open(SHELL).then((cache) => hold(cache, paths)));
});

sw.addEventListener('fetch', (event) => {
	const request = event.request;
	if (request.method !== 'GET') return;
	const url = new URL(request.url);
	if (url.origin !== sw.location.origin) return;
	if (url.pathname.startsWith(IMMUTABLE)) event.respondWith(immutable(event));
	else if (request.mode === 'navigate' && url.pathname === DOC) event.respondWith(doc(event));
});

// A hashed file never changes: held, it is served; missing, it is fetched and held.
async function immutable(event: FetchEvent): Promise<Response> {
	const cache = await caches.open(SHELL);
	const held = await cache.match(event.request);
	if (held) return held;
	const r = await fetch(event.request);
	if (r.ok) event.waitUntil(cache.put(event.request, r.clone()));
	return r;
}

// Reuse a held document only when its named assets are held too. A deployment can remove the old
// hashes while this worker still controls the root, and a partial cache would render unstyled HTML.
async function doc(event: FetchEvent): Promise<Response> {
	const cache = await caches.open(SHELL);
	const fresh = fetch(event.request);
	event.waitUntil(
		fresh
			.then(async (response) => {
				if (!response.ok || response.type !== 'basic' || response.redirected) return;
				const copy = response.clone();
				const html = await response.clone().text();
				if (await hold(cache, named(html))) {
					await cache.put(DOC, copy);
				}
			})
			.catch(() => undefined)
	);
	const held = await cache.match(DOC);
	if (!held) return fresh;
	const paths = named(await held.clone().text());
	const assets = await Promise.all(paths.map((path) => cache.match(path)));
	if (assets.some((asset) => !asset)) return fresh.catch(() => held);
	return held;
}
