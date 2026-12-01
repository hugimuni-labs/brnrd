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

export function dayLabel(at: string, now: number): string {
	const date = new Date(at);
	const today = new Date(now);
	const when = date.toDateString();
	if (when === today.toDateString()) return 'Today';
	today.setDate(today.getDate() - 1);
	if (when === today.toDateString()) return 'Yesterday';
	return date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' });
}

// The first lines a long message shows before "more".
export const CLAMP_LINES = 6;
