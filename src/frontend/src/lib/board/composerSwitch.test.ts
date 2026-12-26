import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import {
	awakeWords,
	composerPlaceholder,
	deskSwitch,
	engineWord,
	switchChoices,
	switchLabel
} from './composerSwitch.ts';

test('the engine is the short word of the seat body, or the shell alone', () => {
	equal(engineWord('claude/opus'), 'opus');
	equal(engineWord('opencode-go'), 'opencode-go');
	equal(engineWord('codex/gpt-5'), 'gpt-5');
	equal(engineWord('claude/opus@key'), 'opus');
	equal(engineWord('claude@key'), 'claude');
	equal(engineWord(''), '');
	equal(engineWord(undefined), '');
});

test('a thread open on the desk offers the second switch, beside to brnrd, unswitched by default', () => {
	const s = deskSwitch({ openThread: 'aws-credits', seat: 'claude/opus' });
	deepEqual(s, { thread: 'aws-credits', engine: 'opus', pressed: false });
	equal(switchLabel(s!), 'to aws-credits · opus');
});

test('the second switch is absent without a thread open, or where the box already stands under it', () => {
	equal(deskSwitch({ openThread: null, seat: 'claude/opus' }), null);
	equal(deskSwitch({ openThread: 'inbox', seat: 'claude/opus' }), null);
	equal(
		deskSwitch({ openThread: 'aws-credits', boxThread: 'aws-credits', seat: 'claude/opus' }),
		null
	);
});

test('a reply, an answer or an armed correction keeps the box on its dot, with no second switch', () => {
	equal(deskSwitch({ openThread: 'aws-credits', replying: true, seat: 'claude/opus' }), null);
	equal(deskSwitch({ openThread: 'aws-credits', answering: 'w-1', seat: 'claude/opus' }), null);
	equal(deskSwitch({ openThread: 'aws-credits', armed: 'w-1', seat: 'claude/opus' }), null);
});

test('it shows pressed only after the person pressed it, and the engine comes from the seat pin first', () => {
	const pressed = deskSwitch({
		openThread: 'aws-credits',
		pressedThread: 'aws-credits',
		seat: 'opencode-go'
	});
	deepEqual(pressed, { thread: 'aws-credits', engine: 'opencode-go', pressed: true });
	equal(switchLabel(pressed!), 'to aws-credits · opencode-go');
	const fallback = deskSwitch({
		openThread: 'aws-credits',
		strands: [{ body: 'claude/opus' }]
	});
	deepEqual(fallback, { thread: 'aws-credits', engine: 'opus', pressed: false });
	const bare = deskSwitch({ openThread: 'aws-credits' });
	deepEqual(bare, { thread: 'aws-credits', engine: '', pressed: false });
	equal(switchLabel(bare!), 'to aws-credits');
});

test('the placeholder names the thread only while the switch is pressed', () => {
	const off = deskSwitch({ openThread: 'charlie', seat: 'claude/opus' });
	const on = deskSwitch({ openThread: 'charlie', seat: 'claude/opus', pressedThread: 'charlie' });
	equal(composerPlaceholder(off), 'write to brnrd…');
	equal(composerPlaceholder(on), 'write to charlie…');
	equal(composerPlaceholder(null), 'write to brnrd…');
});

test('the pill reads who is awake on the open thread, on which tank and how much is left', () => {
	const fuel = [
		{
			shell: 'claude',
			state: 'ok',
			gauges: [
				{ window: 'session', left_pct: 96 },
				{ window: 'week', left_pct: 2 }
			]
		},
		{ shell: 'key', tank: 'key', state: 'ok', spent_usd: 1.2, cap_usd: 10 },
		{ shell: 'codex', state: 'dry', gauges: [{ window: 'week', left_pct: 0 }] }
	];
	equal(awakeWords({ seat: 'claude/opus', fuel }).words, 'opus · session 96% left · week 2% left');
	equal(
		awakeWords({ seat: 'claude/opus', strands: [{ body: 'claude/opus', state: 'working' }], fuel })
			.live,
		true
	);
	// the live strand wins over the seat pin
	deepEqual(
		awakeWords({ seat: 'codex', strands: [{ body: 'claude/opus@key', state: 'working' }], fuel }),
		{
			body: 'claude/opus@key',
			live: true,
			words: 'opus · on the key · 1.20 of 10 USD'
		}
	);
});

test('the switch lists only choices it can prove runnable and marks the rest', () => {
	const fuel = [
		{ shell: 'claude', state: 'ok', gauges: [{ window: 'session', left_pct: 96 }] },
		{ shell: 'key', tank: 'key', state: 'ok', spent_usd: 1.2, cap_usd: 10 },
		{ shell: 'codex', state: 'dry', error: 'quota unavailable', gauges: [] }
	];
	const choices = switchChoices(
		['claude/opus', 'claude/opus@key', 'codex', 'codex/core', 'nobody/x'],
		fuel
	);
	deepEqual(
		choices.map((c) => [c.choice, c.runnable, c.why ?? '']),
		[
			['claude/opus', true, ''],
			['claude/opus@key', true, ''],
			['codex/core', false, 'quota unavailable'],
			['codex', false, 'quota unavailable'],
			['nobody/x', false, 'unproven']
		]
	);
	equal(choices[1].fuel, '1.20 USD spent · 10 USD daily cap');
});

test('models sort newest first within their shared tank', () => {
	const rows = switchChoices(
		['codex/gpt-5.6', 'codex/gpt-6.1'],
		[{ shell: 'codex', state: 'ok' }],
		{ 'codex/gpt-5.6': 'gpt-5.6', 'codex/gpt-6.1': 'gpt-6.1' }
	);
	deepEqual(
		rows.map((r) => r.choice),
		['codex/gpt-6.1', 'codex/gpt-5.6']
	);
	equal(rows[0].group, rows[1].group);
});

test('single-number GPT versions sort between 6.1 and 5.6', () => {
	const names = ['gpt-5.6-sol', 'gpt-6-sol', 'gpt-6.1-sol'];
	const choices = names.map((n) => `codex/${n}`);
	const models = Object.fromEntries(choices.map((c, i) => [c, names[i]]));
	deepEqual(
		switchChoices(choices, [{ shell: 'codex', state: 'ok' }], models).map((r) => r.choice),
		[choices[2], choices[1], choices[0]]
	);
});

test('unavailable inventory stays out of slash choices and retains distinct reasons', async () => {
	const { slashChoices } = await import('./slash.ts');
	const unavailable = {
		'claude/failed': 'failed when last tried',
		'claude/refused': 'not signed in'
	};
	const bodies = { choices: ['claude/opus'], unavailable, commands: ['/body'] };
	deepEqual(slashChoices('/body ', bodies), ['/body claude/opus']);
	const rows = switchChoices(
		Object.keys(unavailable),
		[{ shell: 'claude', state: 'ok' }],
		{},
		unavailable
	);
	equal(
		rows.every((row) => !row.runnable),
		true
	);
	deepEqual(new Set(rows.map((row) => row.why)), new Set(Object.values(unavailable)));
});
