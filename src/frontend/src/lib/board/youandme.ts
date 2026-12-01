// The "You & me" tab: only his letters and the resident's letters to his channel, as one chat. Pure, so node --test
// reads it; YouAndMe.svelte only renders.
import type { Letter } from './types.ts';
import { byAt, dated } from './text.ts';

export type Say = { letter: Letter; his: boolean };

// His letters (a letter he just wrote from this page too, before the ledger shows it) and the resident's letters to
// a person's channel. Notices, thread-to-thread letters and notes are left out. Oldest first.
export function conversation(letters: Letter[]): Say[] {
	const out: Say[] = [];
	for (const letter of [...letters].filter(dated).sort(byAt)) {
		if (letter.notice) continue;
		if (letter.person) out.push({ letter, his: true });
		else if (String(letter.to || '').startsWith('channel:')) out.push({ letter, his: false });
	}
	return out;
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const two = (n: number) => String(n).padStart(2, '0');

// Today: 14:02. Earlier: 30 Nov 14:02 (with the year when it is not this one). In the reader's local time.
export function timeLabel(at: string, now: number): string {
	const d = new Date(at);
	if (Number.isNaN(d.getTime())) return '';
	const n = new Date(now);
	const clock = `${two(d.getHours())}:${two(d.getMinutes())}`;
	if (d.toDateString() === n.toDateString()) return clock;
	const year = d.getFullYear() === n.getFullYear() ? '' : ` ${d.getFullYear()}`;
	return `${d.getDate()} ${MONTHS[d.getMonth()]}${year} ${clock}`;
}

// The first lines a long message shows before "more".
export const CLAMP_LINES = 6;
