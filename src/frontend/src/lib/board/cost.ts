// What a delivered wish cost, as the loom counted it from the engines' own records (cost.py).
// The row shows the short form; the selected row shows the kinds, kept apart.
import type { Cost } from './types.ts';

export function tokens(n: number): string {
	if (n >= 1_000_000) return (n / 1_000_000).toFixed(1).replace(/\.0$/, '') + 'M';
	if (n >= 1_000) return Math.floor(n / 1_000) + 'k';
	return String(n);
}

export function span(seconds: number): string {
	const h = Math.floor(seconds / 3600);
	const m = Math.floor((seconds % 3600) / 60);
	if (h >= 48) return `${Math.floor(h / 24)}d${h % 24}h`;
	return h ? `${h}h${String(m).padStart(2, '0')}m` : `${m}m`;
}

function cacheShare(c: Cost): number {
	return c.raw ? Math.round((100 * c.usage.cache_read) / c.raw) : 0;
}

// The same words as the delivered line, so the board and the letter agree.
export function costShort(c: Cost): string {
	const bodies = `${c.bodies} bod${c.bodies === 1 ? 'y' : 'ies'}`;
	const shared = c.shared?.length ? ` · shared with ${c.shared.join(', ')}` : '';
	return `${tokens(c.weighted)} weighted (${tokens(c.raw)} raw, ${cacheShare(c)}% cache reads) · ${span(c.seconds)} · ${bodies}${shared}`;
}

export function costKinds(c: Cost): string {
	const u = c.usage;
	const engines = c.engines.length ? ' · ' + c.engines.join(', ') : '';
	return `input ${tokens(u.input)} · output ${tokens(u.output)} · cache read ${tokens(u.cache_read)} · cache write ${tokens(u.cache_write)}${engines}`;
}

export function costMissing(c: Cost): string {
	const said = (c.unread || []).map((shell) => `${shell} bodies`);
	said.push(...(c.lost || []).map((shell) => `${shell} bodies with no record left`));
	if (c.teller) said.push(`${c.teller}'s reading and review`);
	return said.length ? 'not counted: ' + said.join(', ') : '';
}
