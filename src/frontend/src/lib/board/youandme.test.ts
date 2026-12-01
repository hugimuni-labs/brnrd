import { test } from 'node:test';
import { equal } from 'node:assert/strict';
import { timeLabel } from './youandme.ts';

test('a time is HH:MM today, a date and time before, the year when it is another', () => {
	const at = new Date(2026, 10, 30, 14, 2).toISOString();
	const now = new Date(2026, 11, 1, 9, 5).getTime();
	equal(timeLabel(new Date(2026, 11, 1, 8, 7).toISOString(), now), '08:07');
	equal(timeLabel(at, now), '30 Nov 14:02');
	equal(timeLabel(new Date(2025, 11, 31, 23, 59).toISOString(), now), '31 Dec 2025 23:59');
	equal(timeLabel('nonsense', now), '');
});
