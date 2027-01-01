// A transaction completing, rather than a request succeeding, is the receipt for keeping a press.
import type { DeskContext } from './types.ts';
export type Queued = {
	id: string;
	owner: string;
	typedBy?: string;
	body: string;
	at: string;
	extra: {
		from_draft: string;
		desk?: DeskContext;
		pressed_at?: string;
		thread?: string;
		aside?: boolean;
		wish?: string;
		verdict?: string;
		delivery_id?: string;
		re?: string;
	};
	files: { id: string; name: string; type: string; bytes: ArrayBuffer | File; token?: string }[];
	held?: string;
	blocksQueue?: boolean;
	chatBubble?: boolean;
	renewedFiles?: boolean;
};
export const isChatQueued = (q: Queued) =>
	!!q.chatBubble && !q.extra.aside && (!q.extra.thread || q.extra.thread === 'inbox');

const replyRefusals = new Set([
	'not sent: Value error, wish and verdict come together',
	'not sent: wish is a wish id',
	'not sent: verdict is agree or correct',
	'not sent: invalid delivery id',
	'not sent: re names no letter in this home'
]);

export function plainRefusal(message: string) {
	if (replyRefusals.has(message))
		return 'not sent: this reply could not be linked. Reload the page, then tap Retry.';
	if (
		message.startsWith('not sent: Value error,') ||
		message === 'not sent: invalid from_draft' ||
		message === 'not sent: typed_by is a strand id'
	)
		return 'not sent: brnrd could not accept this message. Reload the page and try again.';
	return message;
}

const DB = 'board.outbox';
async function database(): Promise<IDBDatabase> {
	return new Promise((resolve, reject) => {
		const req = indexedDB.open(DB, 1);
		req.onupgradeneeded = () => {
			const store = req.result.createObjectStore('letters', { keyPath: ['owner', 'id'] });
			store.createIndex('owner', 'owner');
		};
		req.onsuccess = () => resolve(req.result);
		req.onerror = () => reject(req.error);
		req.onblocked = () => reject(new Error('storage is blocked'));
	});
}
async function transaction<T>(
	mode: IDBTransactionMode,
	run: (s: IDBObjectStore) => IDBRequest<T>
): Promise<T> {
	const db = await database();
	try {
		return await new Promise<T>((resolve, reject) => {
			const tx = db.transaction('letters', mode),
				req = run(tx.objectStore('letters'));
			tx.oncomplete = () => resolve(req.result);
			tx.onabort = () => reject(tx.error ?? new Error('storage refused the message'));
			tx.onerror = () => reject(tx.error);
		});
	} finally {
		db.close();
	}
}
export const keepQueued = (q: Queued) => transaction('readwrite', (s) => s.put(q));
export const removeQueued = (owner: string, id: string) =>
	transaction('readwrite', (s) => s.delete([owner, id]));
export async function readQueued(owner: string) {
	return ((await transaction('readonly', (s) => s.index('owner').getAll(owner))) as Queued[])
		.map((q) => (q.held ? { ...q, held: plainRefusal(q.held) } : q))
		.sort((a, b) => a.at.localeCompare(b.at));
}

export type Delivered = { id?: string; thread?: string };

export type DirectOptions = {
	base: string;
	fetch: typeof fetch;
	upload: (file: File, owner: string) => Promise<string>;
	post: (q: Queued, tokens: string[]) => Promise<Delivered>;
	offline?: () => boolean;
};

// The steps #drainOutbox takes for one letter — verify the account, upload its files, post the letter — without
// the device queue. A phone that refuses to store an offline copy still sends.
export async function directSend(q: Queued, o: DirectOptions): Promise<Delivered> {
	const stay = 'message and files stay here';
	const reason = (e: unknown) => {
		const m = (e instanceof Error ? e.message : String(e)).replace(/^not sent:\s*/, '');
		return m || 'no answer from brnrd';
	};
	const fail = (why: string) =>
		new Error(why === 'offline' ? `offline: not sent; ${stay}` : `not sent: ${why}; ${stay}`);
	let identity: Response;
	try {
		identity = await o.fetch(`${o.base}/send-owner`, {
			cache: 'no-store',
			signal: AbortSignal.timeout(15000)
		});
	} catch {
		throw fail(o.offline?.() ? 'offline' : 'no answer from brnrd');
	}
	if (identity.status === 401 || identity.status === 403) throw fail('account not verified');
	if (!identity.ok) throw fail(o.offline?.() ? 'offline' : 'no answer from brnrd');
	const { owner } = await identity.json().catch(() => ({ owner: '' }));
	if (owner !== q.owner) throw fail('account changed');
	for (const f of q.files)
		if (!f.token) {
			try {
				const file = new File([f.bytes], f.name, { type: f.type });
				f.token = await o.upload(file, q.owner);
			} catch (e) {
				throw fail(reason(e));
			}
		}
	const tokens = q.files.map((f) => f.token!);
	try {
		return await o.post(q, tokens);
	} catch (e) {
		throw fail(reason(e));
	}
}

// Keep the letter in the device queue; a storage refusal falls back to sending it directly, once.
export async function keepOrSend(
	q: Queued,
	keep: (q: Queued) => Promise<unknown>,
	send: (q: Queued) => Promise<Delivered>
): Promise<{ queued: true } | { queued: false; sent: Delivered }> {
	try {
		await keep(q);
		return { queued: true };
	} catch {
		return { queued: false, sent: await send(q) };
	}
}
