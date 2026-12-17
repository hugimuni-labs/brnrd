import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { composerPlaceholder, deskSwitch, engineWord, switchLabel } from './composerSwitch.ts';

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
