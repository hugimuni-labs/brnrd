// A transaction completing, rather than a request succeeding, is the receipt for keeping a press.
export type Queued = {
	id: string;
	owner: string;
	typedBy?: string;
	body: string;
	at: string;
	extra: {
		from_draft: string;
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
	renewedFiles?: boolean;
};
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
	return ((await transaction('readonly', (s) => s.index('owner').getAll(owner))) as Queued[]).sort(
		(a, b) => a.at.localeCompare(b.at)
	);
}
