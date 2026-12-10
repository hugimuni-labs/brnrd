import { deepEqual, equal, ok } from 'node:assert/strict';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { after, test } from 'node:test';
import { compile } from 'svelte/compiler';
import { render } from 'svelte/server';
import { askButtons, strip } from './calls.ts';
import type { Call, Result, Wish } from './types.ts';

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, 'ui');
const markGen = join(here, '..', '.mark.strip.generated.mjs');
const cardGen = join(ui, '.callCard.strip.generated.mjs');
const resultGen = join(ui, '.resultStrip.strip.generated.mjs');
const askGen = join(ui, '.askButtons.strip.generated.mjs');

const verdict = (wish: string, o: Partial<Call> = {}): Call => ({
	kind: 'verdict',
	wish,
	line: `${wish} is done`,
	at: '2026-11-30T12:00:00Z',
	...o
});
const wishWith = (id: string, results: Result[]): Wish => ({
	wish: id,
	line: id,
	state: 'delivered',
	stamps: [],
	results
});
const done = (r: Result): Result => ({ delivered: true, ...r });

test('each result kind the ledger records becomes one strip with a literal kind and label', () => {
	const wishes = [
		wishWith('w-pr', [
			done({
				delivery_id: 'd1',
				kind: 'pr',
				ref: 'https://github.com/o/r/pull/7',
				line: 'PR #7 opened'
			})
		]),
		wishWith('w-file', [
			done({ delivery_id: 'd2', kind: 'file', ref: 'notes/a.md', line: 'a note' })
		]),
		wishWith('w-doc', [
			done({ delivery_id: 'd3', kind: 'doc', ref: 'threads/x/README.md', line: 'x done' })
		]),
		wishWith('w-url', [
			done({ delivery_id: 'd4', kind: 'url', ref: 'https://npmjs.com/brnrd', line: 'published' })
		]),
		wishWith('w-pic', [
			done({ delivery_id: 'd5', kind: 'file', ref: 'shots/ask.PNG', line: 'the ask slide' })
		]),
		wishWith('w-webpic', [
			done({ delivery_id: 'd6', kind: 'url', ref: 'https://x.dev/a.webp?v=2', line: 'a shot' })
		]),
		wishWith('w-ci', [done({ delivery_id: 'd7', kind: 'ci', ref: 'o/r@abc', line: 'green' })]),
		wishWith('w-pid', [done({ delivery_id: 'd8', kind: 'pid', ref: '4242', line: 'running' })]),
		wishWith('w-letter', [
			done({ delivery_id: 'd9', kind: 'letter', ref: 'letter:1', line: 'answered' })
		]),
		wishWith('w-odd', [done({ delivery_id: 'd10', kind: 'sketch', ref: 'a.png', line: 'odd' })])
	];
	const got = (id: string, d: string) => strip(verdict(id, { delivery_id: d }), wishes);
	deepEqual(got('w-pr', 'd1'), {
		kind: 'change',
		label: 'a code change',
		detail: 'PR #7 opened',
		ref: 'https://github.com/o/r/pull/7'
	});
	deepEqual(got('w-file', 'd2'), {
		kind: 'file',
		label: 'a file',
		detail: 'a note',
		ref: 'notes/a.md'
	});
	deepEqual(got('w-doc', 'd3')?.kind, 'file');
	deepEqual(got('w-doc', 'd3')?.label, 'a file');
	deepEqual(got('w-url', 'd4'), {
		kind: 'link',
		label: 'a link',
		detail: 'published',
		ref: 'https://npmjs.com/brnrd',
		host: 'npmjs.com'
	});
	deepEqual([got('w-pic', 'd5')?.kind, got('w-pic', 'd5')?.label], ['picture', 'a picture']);
	deepEqual(got('w-webpic', 'd6')?.kind, 'picture');
	equal(got('w-ci', 'd7'), null, 'ci has no strip');
	equal(got('w-pid', 'd8'), null, 'pid has no strip');
	equal(got('w-letter', 'd9'), null, 'letter has no strip');
	equal(got('w-odd', 'd10'), null, 'an unknown kind has no strip, even with an image ref');
});

test('the delivery_id picks the result; the ref shape reads only where the record is absent', () => {
	const wishes = [
		wishWith('w-two', [
			done({ delivery_id: 'a', kind: 'file', ref: 'old.md', line: 'first' }),
			done({ delivery_id: 'b', kind: 'pr', ref: 'https://github.com/o/r/pull/9', line: 'second' })
		])
	];
	equal(strip(verdict('w-two', { delivery_id: 'a' }), wishes)?.kind, 'file');
	equal(strip(verdict('w-two', { delivery_id: 'b' }), wishes)?.kind, 'change');
	equal(
		strip(verdict('w-two', { delivery_id: 'zz' }), wishes),
		null,
		'a delivery with no record is not guessed'
	);
	// no wish record at all: the call's own ref and result line
	const bare = (ref: string) => strip(verdict('w-none', { ref, result: 'the line' }), []);
	deepEqual(bare('https://github.com/o/r/pull/3'), {
		kind: 'change',
		label: 'a code change',
		detail: 'the line',
		ref: 'https://github.com/o/r/pull/3'
	});
	equal(bare('brnrd#2933')?.kind, 'change');
	equal(bare('other-repo#12')?.kind, 'change');
	equal(bare('some-org/other-repo#12')?.kind, 'change');
	equal(bare('PR #44')?.kind, 'change');
	equal(bare('https://git.example.org/team/proj/pull/5')?.kind, 'change');
	equal(bare('notes#x'), null, 'a hash that is not a number is not a pull');
	equal(bare('shots/a.jpg')?.kind, 'picture');
	equal(bare('https://x.dev/page')?.kind, 'link');
	equal(bare('threads/bravo/README.md')?.kind, 'file');
	equal(bare('s-ae66-x/a9'), null);
	equal(strip(verdict('w-none'), []), null, 'a plain answer has no strip');
});

test('an ask never has a strip', () => {
	const ask = verdict('w-a', { kind: 'ask', ref: 'https://github.com/o/r/pull/3' });
	equal(strip(ask, []), null);
});

function compileFile(path: string, name: string, rewrite: [string, string][]): string {
	let code = compile(readFileSync(path, 'utf8'), {
		generate: 'server',
		runes: true,
		filename: path,
		name
	}).js.code;
	for (const [from, to] of rewrite) code = code.replaceAll(from, to);
	return code;
}
const wipe = () => {
	rmSync(markGen, { force: true });
	rmSync(cardGen, { force: true });
	rmSync(resultGen, { force: true });
	rmSync(askGen, { force: true });
};
after(wipe);

async function card(call: Call, extra: Record<string, unknown> = {}) {
	writeFileSync(markGen, compileFile(join(here, '..', 'Mark.svelte'), 'Mark', []));
	writeFileSync(resultGen, compileFile(join(ui, 'ResultStrip.svelte'), 'ResultStrip', []));
	writeFileSync(askGen, compileFile(join(ui, 'AskButtons.svelte'), 'AskButtons', []));
	writeFileSync(
		cardGen,
		compileFile(join(ui, 'CallCard.svelte'), 'CallCard', [
			[`from '../../Mark.svelte'`, `from '../../.mark.strip.generated.mjs'`],
			[`from './ResultStrip.svelte'`, `from './.resultStrip.strip.generated.mjs'`],
			[`from './AskButtons.svelte'`, `from './.askButtons.strip.generated.mjs'`]
		])
	);
	try {
		const module = await import(`${cardGen}?t=${process.pid}-${Math.random()}`);
		return render(module.default, {
			props: { call, thread: 'bravo', onPick() {}, onWrite() {}, onTag() {}, ...extra }
		}).body;
	} finally {
		wipe();
	}
}

test('a verdict card has exactly two buttons below the sentence, accept then correct', async () => {
	const html = await card(verdict('w-b'));
	const btns = html.slice(html.indexOf('class="btns'));
	const labels = [...btns.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((m) => m[1]);
	deepEqual(labels, ['accept', 'correct']);
	ok(/data-act="agree"/.test(btns) && /data-act="correct"/.test(btns));
	ok(!html.includes('write…'), 'a verdict has no write… button');
});

test('an ask has no done and no write…: a card outside a board draws no ask button', async () => {
	const html = await card(verdict('w-q', { kind: 'ask', choices: ['yes'] }));
	ok(!html.includes('class="btns'), 'no box to answer into, so no buttons');
	ok(!/>done</.test(html) && !html.includes('write…'));
});

// board-lens rule 3: the buttons the resident named, the same set the loom's view/yours gives (board.py ask_actions)
test('askButtons: named replies then other; a plain reply has reply; a press is one button', () => {
	const labels = (c: Partial<Call>) => askButtons(c).map((x) => `${x.kind}:${x.label}`);
	deepEqual(labels({ choices: ['ship it', 'wait'] }), [
		'choice:ship it',
		'choice:wait',
		'answer:other'
	]);
	deepEqual(labels({}), ['answer:reply']);
	deepEqual(labels({ ask_type: 'choice', rec: 'A' }), ['answer:reply'], 'a rec is not a button');
	deepEqual(labels({ answered_by: 'press' }), ['press:done']);
	deepEqual(labels({ answered_by: 'press', choices: ['restarted'] }), ['press:restarted']);
	deepEqual(labels({ ask_type: 'action', steps: ['x'] }), ['press:done']);
	deepEqual(labels({ answered_by: 'merge:o/r#1' }), []);
	ok((askButtons({ choices: ['a', 'b'] })[0] as { first: boolean }).first);
});

test('the strip sits under the sentence, before the buttons, only when a result is given', async () => {
	const withStrip = await card(verdict('w-s'), {
		strip: { kind: 'change', label: 'a code change', detail: 'PR #7 opened', ref: 'x' },
		onStrip() {}
	});
	const at = (s: string) => withStrip.indexOf(s);
	ok(
		at('class="sentence"') < at('data-strip="change"') &&
			at('data-strip="change"') < at('class="btns')
	);
	ok(withStrip.includes('a code change') && withStrip.includes('PR #7 opened'));
	const plain = await card(verdict('w-p'));
	ok(!plain.includes('data-strip'), 'a plain answer has no strip');
});

test('a link strip is an anchor to the ref, opening outside, and has no button', async () => {
	const html = await card(verdict('w-l'), {
		strip: {
			kind: 'link',
			label: 'a link',
			detail: 'brnrd 0.8.0',
			ref: 'https://npmjs.com/brnrd',
			host: 'npmjs.com'
		},
		onStrip() {}
	});
	const anchor = html.match(/<a [^>]*data-strip="link"[^>]*>/)?.[0] ?? '';
	ok(anchor.includes('href="https://npmjs.com/brnrd"'), 'the ref is the href');
	ok(anchor.includes('target="_blank"') && anchor.includes('rel="noopener"'));
	ok(html.includes('brnrd 0.8.0 · npmjs.com'), 'the line, then the host');
	ok(!/<button[^>]*data-strip/.test(html), 'no strip button for a link');
	const btns = html.slice(html.indexOf('class="btns'));
	deepEqual(
		[...btns.matchAll(/<button[^>]*>([^<]*)<\/button>/g)].map((m) => m[1]),
		['accept', 'correct']
	);
});
