// The composer's second switch: with a thread open on the desk (the thread column beside the chat), the box still
// says "to brnrd" and offers the open thread beside it. A press aims the box at that thread; a press again (or on
// "to brnrd") brings it back. It never switches by itself. The engine is shown because a letter wakes a body and
// costs fuel, read from the thread's seat pin (`body:`) and falling back to the body that last held the thread.
export type DeskSwitch = { thread: string; engine: string; pressed: boolean };

export function engineWord(body: string | undefined): string {
	// A body label may name its tank (`claude/opus@key`): the engine word is the model alone.
	const label = String(body ?? '')
		.trim()
		.replace(/@[^/@]+$/u, '');
	if (!label) return '';
	const cut = label.lastIndexOf('/');
	return (cut >= 0 ? label.slice(cut + 1) : label).trim();
}

export function deskSwitch({
	openThread,
	boxThread,
	replying,
	answering,
	armed,
	pressedThread,
	seat,
	strands
}: {
	openThread?: string | null;
	boxThread?: string;
	replying?: boolean;
	answering?: string | null;
	armed?: string | null;
	pressedThread?: string;
	seat?: string;
	strands?: { body?: string }[];
}): DeskSwitch | null {
	if (!openThread || openThread === 'inbox' || openThread === boxThread) return null;
	if (replying || answering || armed) return null;
	const body = seat || (strands?.length ? strands[strands.length - 1]?.body : '') || '';
	return { thread: openThread, engine: engineWord(body), pressed: pressedThread === openThread };
}

export function switchLabel(s: DeskSwitch): string {
	return s.engine ? `to ${s.thread} · ${s.engine}` : `to ${s.thread}`;
}

// The text nearest the cursor names the place a typed letter goes: the open thread only while the switch is pressed.
export function composerPlaceholder(s: DeskSwitch | null): string {
	return s?.pressed ? `write to ${s.thread}…` : 'write to brnrd…';
}

// The body side of the same pill: who is awake on the open thread, on which tank and how much fuel is left, and
// the choices a press switches to. A choice the read cannot prove runnable is listed and marked, never offered.
import { bodyWords } from './parts.ts';
import { keyFuelWords } from '../loomSnapshot.ts';

export type SwitchFuel = {
	shell?: string;
	state?: string;
	error?: string;
	reason?: string;
	gauges?: { window?: string; left_pct?: number }[];
	tank?: string;
	spent_usd?: number;
	cap_usd?: number;
};

export type SwitchChoice = {
	choice: string;
	label?: string;
	group?: string;
	shell: string;
	fuel: string;
	runnable: boolean;
	why?: string;
};

export function choiceShell(choice: string): string {
	const bare = String(choice ?? '').replace(/@[^/@]+$/u, '');
	const cut = bare.indexOf('/');
	return (cut < 0 ? bare : bare.slice(0, cut)).trim();
}

export function choiceTank(choice: string): string {
	const at = String(choice ?? '').lastIndexOf('@');
	return at > 0 ? String(choice).slice(at + 1) : '';
}

function gaugeWords(row: SwitchFuel): string {
	const gauges = (row.gauges ?? []).filter((g) => typeof g.left_pct === 'number');
	if (gauges.length)
		return gauges.map((g) => `${g.window ?? 'fuel'} ${Math.round(g.left_pct!)}% left`).join(' · ');
	if (row.state === 'unmetered') return 'no usage readout';
	return row.error || 'fuel unknown';
}

export function switchChoices(
	bodies: string[] | undefined,
	fuel: SwitchFuel[] | undefined,
	models?: Record<string, string | null>,
	unavailable?: Record<string, string>
): SwitchChoice[] {
	const key = (fuel ?? []).find((row) => row.tank === 'key');
	return (bodies ?? [])
		.map((choice) => {
			const shell = choiceShell(choice);
			const tank = choiceTank(choice);
			if (tank === 'key') {
				const dry = key?.state === 'dry' || key?.state === 'error';
				const words = key
					? `${(key.spent_usd ?? 0).toFixed(2)} USD spent · ${typeof key.cap_usd === 'number' ? `${key.cap_usd} USD daily cap` : 'no daily cap set'}`
					: '';
				return {
					choice,
					shell,
					fuel: words,
					runnable: !!key && !dry,
					...(key ? {} : { why: 'no key configured' }),
					...(dry ? { why: key?.error || 'key cap reached' } : {})
				};
			}
			const row = (fuel ?? []).find((r) => r.shell === shell && r.tank !== 'key');
			if (!row) return { choice, shell, fuel: 'unproven', runnable: false, why: 'unproven' };
			const blocked = row.state === 'dry' || row.state === 'error';
			return {
				choice,
				shell,
				fuel: gaugeWords(row),
				runnable: !blocked,
				...(blocked ? { why: row.error || row.state || 'cannot run' } : {})
			};
		})
		.map((row) => {
			if (unavailable?.[row.choice])
				row = { ...row, runnable: false, why: unavailable[row.choice] };
			const model = models?.[row.choice];
			const base = row.choice.replace(/@[^/@]+$/u, '');
			const label = model
				? bodyWords(`${row.shell}/${model}`)
				: bodyWords(base) +
					(!base.includes('/') && ['copilot', 'vibe', 'agy', 'opencode'].includes(base)
						? ' · its own default model'
						: ' · version unknown');
			return {
				...row,
				label,
				group:
					choiceTank(row.choice) === 'key'
						? 'API key · paid per use'
						: `${bodyWords(row.shell)} plan`
			};
		})
		.sort(
			(a, b) =>
				Number(b.runnable) - Number(a.runnable) ||
				Number(a.group.startsWith('API')) - Number(b.group.startsWith('API')) ||
				a.group.localeCompare(b.group) ||
				Number(a.label.includes('version unknown')) - Number(b.label.includes('version unknown')) ||
				(b.label.match(/\d+(?:\.\d+)*/u)?.[0] ?? '').localeCompare(
					a.label.match(/\d+(?:\.\d+)*/u)?.[0] ?? '',
					undefined,
					{ numeric: true }
				) ||
				b.label.localeCompare(a.label, undefined, { numeric: true })
		);
}

export function awakeWords({
	seat,
	strands,
	fuel
}: {
	seat?: string;
	strands?: { body?: string; state?: string }[];
	fuel?: SwitchFuel[];
}): { body: string; live: boolean; words: string } {
	const last = strands?.length ? strands[strands.length - 1] : undefined;
	const live = !!last && (last.state === 'working' || last.state === 'holding');
	const body = (live ? last?.body : undefined) || seat || last?.body || '';
	if (!body) return { body: '', live, words: '' };
	const tank = choiceTank(body);
	const row =
		tank === 'key'
			? fuel?.find((r) => r.tank === 'key')
			: fuel?.find((r) => r.shell === choiceShell(body) && r.tank !== 'key');
	const fuelWords =
		tank === 'key'
			? row
				? `on the key · ${keyFuelWords(row.spent_usd, row.cap_usd)}`
				: 'on the key'
			: row
				? gaugeWords(row)
				: '';
	return { body, live, words: [engineWord(body) || body, fuelWords].filter(Boolean).join(' · ') };
}
