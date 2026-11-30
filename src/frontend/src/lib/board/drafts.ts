import type { Draft } from './types.ts';
import { BASE } from './parts.ts';

export const DRAFTS_KEY = 'board.drafts';
export const DRAFT_PAUSE_MS = 5000;

export type LocalDraft = Draft & { queued?: boolean };
export type ComposerDraft = {
	id?: string;
	thread?: string;
	body: string;
	armed?: string | null;
	delivery_id?: string;
	answering?: string | null;
};
export type DraftCache = {
	items: LocalDraft[];
	editor?: ComposerDraft;
	closed: string[];
};

export function readDrafts(): DraftCache {
	try {
		const cache = JSON.parse(localStorage.getItem(DRAFTS_KEY) || 'null');
		const saved: DraftCache =
			Array.isArray(cache?.items) && Array.isArray(cache?.closed)
				? cache
				: { items: [], closed: [] };
		// Migrate the one held editor on the first reload to this build.
		const old = sessionStorage.getItem('board.draft');
		if (old && !saved.editor) {
			const editor = JSON.parse(old);
			if (typeof editor?.body === 'string') saved.editor = editor;
			localStorage.setItem(DRAFTS_KEY, JSON.stringify(saved));
		}
		if (old) sessionStorage.removeItem('board.draft');
		return saved;
	} catch {
		/* A damaged cache cannot stop the board from loading. */
	}
	return { items: [], closed: [] };
}

export async function postDraft(draft: { id: string; drop: true } | Draft) {
	const body =
		'drop' in draft
			? draft
			: { id: draft.id, rev: draft.rev, body: draft.body, thread: draft.thread };
	const response = await fetch(`${BASE}/drafts`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify(body),
		keepalive: true
	});
	if (!response.ok) {
		const info = await response.json().catch(() => ({}));
		throw new Error(info.error || `HTTP ${response.status}`);
	}
}
