// Ledger ids in the client, walked over the beads part (design §D3, `id → [parent, edge, from, at, label]`): the
// loopback has no /resolve, so a press's normalised id, the composer's ref check and the ids a selection links to
// are read here.
import type { Model } from './types.ts';
import { ancestors, children, type Beads } from './parts.ts';

// A bare thread name in a body (&product-shape) is that thread, not a letter id (ko9os b).
export function normalize(id: string, model: Model | null): string {
	id = String(id).replace(/^&/, '');
	if (!id.startsWith('thread:') && model?.threads.some((t) => t.id === id)) return 'thread:' + id;
	return id;
}

// The composer's ref check: an &token names a bead when the beads hold it whole, as a thread name, or as the tail of
// one letter id (refs.py's short form, `&4954` → `letter:<channel>:4954`). Two letters ending the same way stay unresolved.
export function resolveRef(beads: Beads, model: Model | null, token: string): string | null {
	const id = normalize(token, model);
	if (id in beads) return id;
	const tail = Object.keys(beads).filter((k) => k.endsWith(':' + token) || k.endsWith('/' + token));
	return tail.length === 1 ? tail[0] : null;
}

// The ids a selected item links to on the board (53vuyk): the bead panel's, so the chain up to its source, the item
// and what hangs below it. A letter whose chain crosses a wish links to that wish's cards.
export function panelIds(beads: Beads, id: string | null): ReadonlySet<string> {
	if (!id) return new Set();
	return new Set([...ancestors(beads, id).map((a) => a.id), id, ...children(beads, id)]);
}

// A forge ref's address: a URL as it is, `owner/repo#N` (what a granting stamp records) and `PR #N` / `brnrd#N` as
// the pull (the forge redirects an issue's number); anything else has none.
export function forgeHref(r: string | null | undefined): string | null {
	r = String(r || '').trim();
	if (/^https?:\/\//.test(r)) return r;
	const n = r.match(/^([\w.-]+\/[\w.-]+)#(\d+)$/) || r.match(/^(?:PR |brnrd)#(\d+)$/);
	if (!n) return null;
	return n.length === 3
		? `https://github.com/${n[1]}/pull/${n[2]}`
		: `https://github.com/hugimuni-labs/brnrd/pull/${n[1]}`;
}

// File results name paths on the self's main branch (loom verify._file).
// The thread's browse link carries the forge and repository for this board.
export function selfFileHref(ref: string, threads: { url?: string }[]): string | null {
	if (/^https?:\/\//.test(ref)) return ref;
	const path = ref
		.trim()
		.replace(/^self\//, '')
		.replace(/^\.\//, '')
		.split('/');
	if (path.some((part) => !part || part === '.' || part === '..')) return null;
	for (const { url } of threads) {
		const match = url?.match(
			/^(https:\/\/(?:github\.com|gitlab\.com|codeberg\.org)\/[\w.-]+\/[\w.-]+)\/(tree\/main|-\/tree\/main|src\/branch\/main)\/threads\//
		);
		if (match)
			return `${match[1]}/${match[2].replace('tree/', 'blob/')}/${path.map(encodeURIComponent).join('/')}`;
	}
	return null;
}
