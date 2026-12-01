import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { conversation, timeLabel } from './youandme.ts';
import type { Letter } from './types.ts';

const L = (id: string, at: string, extra: Partial<Letter> = {}): Letter => ({
	id,
	at,
	from: 'x',
	body: id,
	...extra
});

test('only his letters and the resident’s letters to a channel, oldest first', () => {
	const rows = conversation([
		L('c', '2026-12-01T10:03:00Z', { to: 'channel:telegram:1' }),
		L('a', '2026-12-01T10:01:00Z', { person: true }),
		L('note', '2026-12-01T10:02:00Z', { to: 'thread:inbox' }),
		L('notice', '2026-12-01T10:02:30Z', { notice: true, to: 'channel:telegram:1' }),
		L('plain', '2026-12-01T10:02:40Z'),
		L('undated', '', { person: true }),
		L('p', '2026-12-01T10:04:00Z', { person: true, pendingNote: true })
	]);
	deepEqual(
		rows.map((r) => [r.letter.id, r.his]),
		[
			['a', true],
			['c', false],
			['p', true]
		]
	);
});

test('a time is HH:MM today, a date and time before, the year when it is another', () => {
	const at = new Date(2026, 10, 30, 14, 2).toISOString();
	const now = new Date(2026, 11, 1, 9, 5).getTime();
	equal(timeLabel(new Date(2026, 11, 1, 8, 7).toISOString(), now), '08:07');
	equal(timeLabel(at, now), '30 Nov 14:02');
	equal(timeLabel(new Date(2025, 11, 31, 23, 59).toISOString(), now), '31 Dec 2025 23:59');
	equal(timeLabel('nonsense', now), '');
});
