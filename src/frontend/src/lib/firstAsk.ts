// The landing and chat share this origin's storage across sign-in and setup.
const KEY = 'brnrd.firstAsk';
const MAX_LENGTH = 10_000;
const LIFETIME = 7 * 24 * 60 * 60 * 1000;

type FirstAsk = { body: string; expiresAt: number };

export function rememberFirstAsk(body: string): void {
	try {
		const text = body.slice(0, MAX_LENGTH);
		if (text.trim())
			localStorage.setItem(KEY, JSON.stringify({ body: text, expiresAt: Date.now() + LIFETIME }));
		else localStorage.removeItem(KEY);
	} catch {
		// Sign-in still works if browser storage is unavailable.
	}
}

export function readFirstAsk() {
	try {
		const raw = localStorage.getItem(KEY);
		if (!raw) return;
		const ask: Partial<FirstAsk> | null = JSON.parse(raw);
		if (
			typeof ask?.body === 'string' &&
			ask.body.length <= MAX_LENGTH &&
			ask.body.trim() &&
			typeof ask.expiresAt === 'number' &&
			ask.expiresAt > Date.now() &&
			ask.expiresAt <= Date.now() + LIFETIME
		)
			return { raw, body: ask.body, expiresAt: ask.expiresAt };
		localStorage.removeItem(KEY);
	} catch {
		// A broken record must not stop the chat from opening.
	}
}

// A stale chat tab must not erase a newer ask saved on the landing.
export function updateFirstAsk(ask: FirstAsk & { raw: string }, body: string) {
	const text = body.slice(0, MAX_LENGTH);
	const raw = JSON.stringify({ body: text, expiresAt: ask.expiresAt });
	try {
		if (localStorage.getItem(KEY) === ask.raw) {
			if (text.trim()) localStorage.setItem(KEY, raw);
			else localStorage.removeItem(KEY);
		}
	} catch {
		// The editor still works for the life of this page.
	}
	return { raw, body: text, expiresAt: ask.expiresAt };
}
