import { test } from 'node:test';
import { deepEqual, ok } from 'node:assert/strict';
import { askButtons } from './calls.ts';
import type { Call } from './types.ts';

test('askButtons: named replies then other; a plain reply has reply; a named press keeps an answer button', () => {
	const labels = (c: Partial<Call>) => askButtons(c).map((x) => `${x.kind}:${x.label}`);
	deepEqual(labels({ choices: ['ship it', 'wait'] }), [
		'choice:ship it',
		'choice:wait',
		'answer:other'
	]);
	deepEqual(labels({}), ['answer:reply']);
	deepEqual(labels({ ask_type: 'choice', rec: 'A' }), ['answer:reply'], 'a rec is not a button');
	deepEqual(labels({ answered_by: 'press' }), ['answer:reply']);
	deepEqual(labels({ answered_by: 'press', choices: ['restarted'] }), [
		'press:restarted',
		'answer:other'
	]);
	deepEqual(labels({ ask_type: 'action', steps: ['x'] }), ['answer:reply']);
	deepEqual(labels({ answered_by: 'merge:o/r#1' }), ['answer:reply']);
	ok((askButtons({ choices: ['a', 'b'] })[0] as { first: boolean }).first);
});
