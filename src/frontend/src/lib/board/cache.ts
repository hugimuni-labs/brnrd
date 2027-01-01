// The board's parts kept in the browser (w-kkghfg2vo6do, his 10361): the phone drops the tab on every switch to
// Telegram, and a restart that fetches 90 parts from nothing takes seconds. Every part GET is remembered in the Cache
// API under its path; the next page primes the Store from it and paints before the network answers, then syncs and
// fetches only the parts whose hash moved. A 401 forgets it all: the next person on this browser gets no board of his.
// `board.cached` in localStorage says, synchronously, that a board is held: the layout skips its curtain and the page
// draws nothing in place of the landing while the cache is read.
// The cache is bounded: it shares the browser's storage with the send outbox and drafts, and a cache with no
// ceiling grew with every part until the phone refused to store a letter. Over the byte cap, the oldest records go
// first; a write the browser refuses for quota evicts the oldest records and tries once more.
import { BASE, type Beads } from './parts.ts';
import type { Index, ThreadPart, Topic, Wish } from './types.ts';

const NAME = 'brnrd-board';
const FLAG = 'board.cached';
// When the held index was stored: a board painted from the cache with no network says how old it is (ios-app split).
const AT = 'board.cachedAt';
// Byte cap for the held parts. Measured on this home's loopback board at 2026-12-18 02:12Z: index 214,068 B, 428
// thread parts 18,739,227 B, topics 11,366 B, unthreaded 283,015 B, beads 3,564,730 B, 3 views (view/yours, work,
// made) 332,738 B — 23,142,036 B (22.07 MiB) cached in all, with only those three view keys written. The cap leaves
// today's board room to grow; the oldest records are dropped first once it is reached.
export const CACHE_MAX_BYTES = 32 * 1024 * 1024;
// At least this much is freed when a quota refusal forces a write to make room for itself.
export const EVICT_MIN_BYTES = 1024 * 1024;
const STAMP = 'x-brnrd-at';
const SIZE = 'x-brnrd-bytes';
// Stamps order the records oldest first; the small counter keeps writes in one millisecond in their written order.
let tick = 0;
const nextStamp = () => Date.now() * 1000 + (tick++ % 1000);

export type Held = {
	index: Index;
	threads: Map<string, ThreadPart>;
	topics: Topic[] | null;
	unthreaded: Wish[] | null;
	beads: Beads | null;
	at: string | null;
};

export type CacheRecord = { key: string; bytes: number; at: number };

const oldestFirst = (records: CacheRecord[]) =>
	[...records].sort((a, b) => a.at - b.at || a.key.localeCompare(b.key));

// Oldest first: the keys to drop so the records left fit inside `cap` bytes. An undated record is the oldest.
export function evictions(records: CacheRecord[], cap: number): string[] {
	const oldest = oldestFirst(records);
	let total = oldest.reduce((n, r) => n + r.bytes, 0);
	const drop: string[] = [];
	for (const r of oldest) {
		if (total <= cap) break;
		drop.push(r.key);
		total -= r.bytes;
	}
	return drop;
}

const store = async () => {
	try {
		return typeof caches === 'undefined' ? null : await caches.open(NAME);
	} catch {
		return null;
	}
};

export function cached(): boolean {
	try {
		return typeof localStorage !== 'undefined' && localStorage.getItem(FLAG) === '1';
	} catch {
		return false;
	}
}

// What the cache holds, with each record's size and write time. A record written before the headers existed is
// measured from its body once, and with `stampLegacy` rewritten with its age (0, the oldest) and size, so later
// scans read headers only.
async function records(c: Cache, stampLegacy = false): Promise<CacheRecord[]> {
	const out: CacheRecord[] = [];
	for (const req of await c.keys()) {
		const res = await c.match(req);
		if (!res) continue;
		const stamp = Number(res.headers.get(STAMP));
		const at = Number.isFinite(stamp) && stamp > 0 ? stamp : 0;
		let bytes = Number(res.headers.get(SIZE));
		if (!Number.isFinite(bytes) || bytes <= 0) {
			const text = await res.clone().text();
			bytes = new TextEncoder().encode(text).length;
			if (stampLegacy) {
				try {
					await c.put(
						req,
						new Response(text, {
							headers: {
								'content-type': res.headers.get('content-type') || 'application/json',
								[STAMP]: String(at),
								[SIZE]: String(bytes)
							}
						})
					);
				} catch {
					/* a full cache stays as it is */
				}
			}
		}
		out.push({ key: req.url, bytes, at });
	}
	return out;
}

async function drop(c: Cache, keys: Set<string>): Promise<void> {
	if (!keys.size) return;
	for (const req of await c.keys()) if (keys.has(req.url)) await c.delete(req);
}

async function trim(c: Cache): Promise<void> {
	const dropped = evictions(await records(c, true), CACHE_MAX_BYTES);
	await drop(c, new Set(dropped));
}

// Once per sync, after the index it names is written: trimming after every part would rescan the whole cache each
// time, and every record from before the headers existed would be read body-first on every part.
async function trimOnce(): Promise<void> {
	const c = await store();
	if (c) await trim(c);
}

// Free at least `needBytes` from the oldest records; a quota refusal retries its write after this.
async function evict(c: Cache, needBytes: number, stampLegacy = false): Promise<number> {
	if (needBytes <= 0) return 0;
	const oldest = oldestFirst(await records(c, stampLegacy));
	let freed = 0;
	const keys = new Set<string>();
	for (const r of oldest) {
		if (freed >= needBytes) break;
		keys.add(r.key);
		freed += r.bytes;
	}
	await drop(c, keys);
	return freed;
}

// Make room for a write the browser refused: drop the oldest cached records (at least a megabyte) for the outbox.
export async function evictOldest(needBytes = EVICT_MIN_BYTES): Promise<number> {
	const c = await store();
	return c ? evict(c, needBytes, true) : 0;
}

// A path is a whole part when it has no query: a window (`?before=`) or a delta (`?since=`) is not.
async function remember(path: string, json: unknown): Promise<void> {
	if (!path.startsWith(BASE + '/') || path.includes('?')) return;
	const c = await store();
	if (!c) return;
	const text = JSON.stringify(json);
	const bytes = new TextEncoder().encode(text).length;
	const body = () =>
		new Response(text, {
			headers: {
				'content-type': 'application/json',
				[STAMP]: String(nextStamp()),
				[SIZE]: String(bytes)
			}
		});
	try {
		await c.put(path, body());
	} catch {
		// A quota refusal or a full store: evict the oldest records, then retry the write once.
		try {
			await evict(c, Math.max(bytes, EVICT_MIN_BYTES), true);
		} catch {
			/* nothing could be freed */
		}
		try {
			await c.put(path, body());
		} catch {
			return; /* a full or refused cache is no cache */
		}
	}
	if (path === `${BASE}/index`) {
		try {
			localStorage.setItem(FLAG, '1');
			localStorage.setItem(AT, new Date().toISOString());
		} catch {
			/* a refused flag is no cache to paint from */
		}
	}
}

// A get that remembers the parts it got; the Store's. The index waits for rememberIndex: kept as it arrived, a page
// that left before its parts did would leave the next one the new index over the old parts, and the next sync would
// trust those hashes and fetch nothing (chromium-recovery, 2026-11-27).
let puts: Promise<void>[] = [];
export const remembering = (get: (path: string) => Promise<unknown>) => (path: string) =>
	get(path).then((j) => {
		if (path !== `${BASE}/index`) puts.push(remember(path, j));
		return j;
	});

// The index a sync has brought every part to, kept after the parts it names.
export async function rememberIndex(index: Index): Promise<void> {
	const parts = puts;
	puts = [];
	await Promise.all(parts);
	await remember(`${BASE}/index`, index);
	try {
		await trimOnce();
	} catch {
		/* untrimmed, the cache still holds what it holds */
	}
}

// The board's last loom line (`loom 14:49Z · 17 letters · as ada`), for the account page (desk-flow §4): brnrd.dev's
// top bar no longer carries it. It names the person, so a sign-out forgets it with the parts.
const LOOM_LINE = 'board.loomLine';
export function rememberLoomLine(line: string) {
	try {
		localStorage.setItem(LOOM_LINE, line);
	} catch {
		/* a full storage keeps the last line */
	}
}
export const loomLine = () =>
	typeof localStorage === 'undefined' ? null : localStorage.getItem(LOOM_LINE);

export async function forget(): Promise<void> {
	try {
		localStorage.removeItem(FLAG);
		localStorage.removeItem(AT);
		localStorage.removeItem(LOOM_LINE);
		if (typeof caches !== 'undefined') await caches.delete(NAME);
	} catch {
		/* nothing held */
	}
}

const read = async (c: Cache, path: string): Promise<unknown> => {
	const r = await c.match(path);
	return r ? r.json().catch(() => null) : null;
};

// What the last page held: the index and every thread part it names that is still cached. A part the byte cap
// evicted is left out; Store.prime leaves it unheld and the first sync fetches it.
export async function restore(): Promise<Held | null> {
	const c = await store();
	if (!c) return null;
	const index = (await read(c, `${BASE}/index`)) as Index | null;
	if (!index || typeof index !== 'object' || !index.parts) return null;
	const names = Object.keys(index.parts).filter((n) => n.startsWith('thread/'));
	const parts = await Promise.all(names.map((n) => read(c, `${BASE}/${n}`)));
	const threads = new Map<string, ThreadPart>();
	names.forEach((n, i) => {
		if (parts[i]) threads.set(n.slice(7), parts[i] as ThreadPart);
	});
	const [topics, unthreaded, beads] = await Promise.all([
		index.parts.topics ? read(c, `${BASE}/topics`) : null,
		index.parts.unthreaded ? read(c, `${BASE}/unthreaded`) : null,
		read(c, `${BASE}/beads`)
	]);
	return {
		index,
		threads,
		topics: topics as Topic[] | null,
		unthreaded: unthreaded as Wish[] | null,
		beads: beads as Beads | null,
		at: localStorage.getItem(AT)
	};
}
