import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import type { Letter } from './types.ts';
import { firstWords, routedLine, routedPairs, routedThread } from './routed.ts';

const L = (id: string, at: string, fields: Partial<Letter> = {}): Letter => ({
	id,
	at,
	from: 'person:ada',
	body: '',
	person: true,
	...fields
});

test('a person letter addressed straight to a thread, and not the conversation, is a routed letter', () => {
	equal(routedThread(L('a', '1', { to: 'thread:bravo', threads: ['bravo'] })), 'bravo');
	equal(routedThread(L('b', '1', { threads: ['bravo'] })), 'bravo');
	equal(routedThread(L('c', '1', { to: 'thread:inbox', threads: ['inbox'] })), undefined);
	equal(routedThread(L('d', '1', { threads: ['inbox', 'bravo'] })), undefined);
	equal(
		routedThread(L('e', '1', { to: 'thread:bravo', threads: ['inbox', 'bravo'], person: false })),
		undefined
	);
	// A person letter that also sits in the conversation's inbox is drawn as a normal chat message, not a routed line.
	equal(routedThread(L('f', '1', { to: 'thread:bravo', threads: ['inbox', 'bravo'] })), undefined);
	equal(
		routedThread(L('g', '1', { to: 'thread:bravo', threads: ['bravo', 'charlie'] })),
		undefined
	);
});

test('the line is "you to <thread>: <first words>", with the words on one line and cut short', () => {
	const routed = L('a', '1', {
		to: 'thread:bravo',
		threads: ['bravo'],
		body: '  Keep the old\n  grammar.  '
	});
	equal(routedLine('bravo', routed), 'you to bravo: Keep the old grammar.');
	equal(firstWords('x'.repeat(100), 20), 'x'.repeat(19) + '…');
});

test('the thread answer is the resident reply naming the routed letter, shown one line under it', () => {
	const person = L('in-bravo', 't2', {
		to: 'thread:bravo',
		threads: ['bravo'],
		body: 'Keep the old grammar.'
	});
	const notice = L('loom/n', 't3', {
		person: false,
		from: 'loom',
		notice: true,
		to: 'thread:inbox',
		re: 'in-bravo',
		body: 'notice'
	});
	const answer = L('s-test-brav/a1', 't4', {
		person: false,
		from: 's-test-brav',
		to: 'channel:relay/loom:ada',
		threads: ['bravo'],
		re: 'in-bravo',
		body: 'On it: keeping the old grammar.'
	});
	const plain = L('in-plain', 't1', { to: 'thread:inbox', threads: ['inbox'], body: 'Hello.' });
	const { pairs, shown } = routedPairs([plain, person, notice, answer]);
	deepEqual(
		pairs.map((p) => [p.letter.id, p.thread, p.answer?.id]),
		[['in-bravo', 'bravo', 's-test-brav/a1']]
	);
	deepEqual([...shown].sort(), ['in-bravo', 's-test-brav/a1']);
});

test('a routed letter with no answer yet shows alone, and a letter: prefix still pairs', () => {
	const person = L('letter:relay:loom:ada:ev1', 't1', {
		to: 'thread:bravo',
		threads: ['bravo'],
		body: 'Please look.'
	});
	const answer = L('s-test-brav/a1', 't2', {
		person: false,
		from: 's-test-brav',
		to: 'channel:relay/loom:ada',
		re: 'relay:loom:ada:ev1',
		body: 'Looking.'
	});
	equal(routedPairs([person, answer]).pairs[0].answer?.id, 's-test-brav/a1');
	equal(routedPairs([person]).pairs[0].answer, undefined);
});
