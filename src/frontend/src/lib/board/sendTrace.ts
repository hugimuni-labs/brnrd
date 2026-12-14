import { BASE } from './parts.ts';
type Trace = { at: string; step: string; error: string; online: boolean; attempt: number };
const KEY = 'board.sendTrace';
let busy = false;
export function traceSend(step: string, attempt = 0) {
	try {
		const rows = JSON.parse(localStorage.getItem(KEY) || '[]') as Trace[];
		rows.push({
			at: new Date().toISOString(),
			step,
			error: 'no answer',
			online: navigator.onLine,
			attempt
		});
		localStorage.setItem(KEY, JSON.stringify(rows.slice(-20)));
	} catch {
		/* diagnostics must never prevent a send */
	}
}
export async function flushTrace() {
	if (busy) return;
	busy = true;
	try {
		const raw = localStorage.getItem(KEY);
		if (!raw) return;
		const r = await fetch(`${BASE}/trace`, {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: raw
		});
		if (r.ok && localStorage.getItem(KEY) === raw) localStorage.removeItem(KEY);
	} catch {
		/* next successful connection tries again */
	} finally {
		busy = false;
	}
}
