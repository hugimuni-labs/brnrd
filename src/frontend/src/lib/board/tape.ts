// A working strand's open call (or its thinking gap) is a live line that ticks, from the open call's start (or the
// last end). The thread view is its wishes (Ledger), so finished calls no longer fold between letters.
import type { Live, Strand, ToolCall } from './types.ts';

export type LiveLine = {
	verb: string;
	since: string;
	abs?: boolean;
	open: ToolCall[];
	say?: string;
};

export const what = (c: ToolCall): string =>
	`${c.tool}${c.arg || c.cmd ? ' · ' + (c.arg || c.cmd) : ''}`;

export function liveOf(s: Strand, live: Record<string, Live>): LiveLine | null {
	const v = live[s.id];
	if (!v) return null;
	const working = s.state === 'working';
	if (v.paused)
		return {
			verb: v.paused_at ? 'paused since' : 'paused',
			since: v.paused_at || '',
			abs: true,
			open: v.open,
			say: v.say
		};
	if (v.open.length)
		return {
			verb: working ? 'running' : 'cut off',
			since: v.open[0].at,
			abs: !working,
			open: v.open,
			say: v.say
		};
	if (working && v.last_end) return { verb: 'thinking', since: v.last_end, open: [], say: v.say };
	return null;
}
