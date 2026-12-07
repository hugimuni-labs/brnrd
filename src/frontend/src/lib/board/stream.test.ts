import { test } from 'node:test';
import { deepEqual, equal } from 'node:assert/strict';
import { minuteOf, stream, STREAM_MARK } from './stream.ts';
import type { Letter, Wish } from './types.ts';

const NOW = Date.parse('2026-11-29T12:00:00Z');
const L = (id: string, at: string, threads: string[], extra: Partial<Letter> = {}): Letter => ({
	id,
	at,
	from: 'x',
	body: `body of ${id}\nsecond line`,
	threads,
	...extra
});
const W = (wish: string, thread: string, extra: Partial<Wish> = {}): Wish => ({
	wish,
	thread,
	line: `line ${wish}`,
	state: 'open',
	stamps: [],
	...extra
});

test('a band is a thread in board order with a mark in the window; settled and empty ones are left out', () => {
	const s = stream(
		['web', '~settled', 'inbox', 'quiet'],
		[
			L('a', '2026-11-29T11:00:00Z', ['inbox'], { person: true }),
			L('old', '2026-11-27T11:00:00Z', ['quiet']),
			L('s', '2026-11-29T11:00:00Z', ['~settled'])
		],
		[W('w-1', 'web', { at: '2026-11-29T06:00:00Z' })],
		NOW
	);
	deepEqual(
		s.bands.map((b) => b.id),
		['web', 'inbox']
	);
	equal(s.span, 12, 'marks from 06:00 to 11:00 take a 12-hour window');
	equal(s.bands[0].marks[0].x, 0.5);
	equal(s.bands[1].marks[0].kind, 'sent', 'his letter is sent until the loom flags it processed');
	equal(s.bands[1].marks[0].title, 'body of a');
});

test("a wish draws its birth, its last delivery and its verdict; a letter its side; notices don't draw", () => {
	const s = stream(
		['t'],
		[
			L('n', '2026-11-29T10:00:00Z', ['t'], { notice: true }),
			L('r', '2026-11-29T09:00:00Z', ['t'])
		],
		[
			W('w-1', 't', {
				stamps: [
					{ stamp: 'heard', at: '2026-11-29T01:00:00Z' },
					{ stamp: 'delivered', at: '2026-11-29T02:00:00Z' },
					{ stamp: 'delivered', at: '2026-11-29T03:00:00Z' }
				],
				verdict: { as: 'agreed', at: '2026-11-29T04:00:00Z' }
			})
		],
		NOW
	);
	deepEqual(
		s.bands[0].marks.map((m) => [
			`${STREAM_MARK[m.kind].kind} ${STREAM_MARK[m.kind].state}`,
			m.at.slice(11, 13)
		]),
		[
			['wish open', '01'],
			['delivery open', '03'],
			['verdict agree', '04'],
			['letter res', '09']
		]
	);
	equal(s.bands[0].marks[2].title, 'agreed: line w-1');
});

test('the time line has a labelled tick every third hour of a day window', () => {
	const s = stream(['t'], [L('a', '2026-11-28T13:00:00Z', ['t'])], [], NOW);
	equal(s.span, 24);
	deepEqual(
		s.ticks.map((t) => t.label),
		['12:00Z', '15:00Z', '18:00Z', '21:00Z', '00:00Z', '03:00Z', '06:00Z', '09:00Z', '12:00Z']
	);
	equal(s.ticks[0].x, 0);
	equal(s.ticks.at(-1)!.x, 1);
});

test('a board quiet for more than the window shows the last day that had anything in it', () => {
	const s = stream(
		['t'],
		[
			L('a', '2026-11-20T12:00:00Z', ['t']),
			L('b', '2026-11-20T00:00:00Z', ['t']),
			L('c', '2026-11-18T00:00:00Z', ['t'])
		],
		[],
		NOW
	);
	equal(new Date(s.to).toISOString(), '2026-11-20T12:00:00.000Z');
	deepEqual(
		s.bands[0].marks.map((m) => [m.ref, m.x]),
		[
			['b', 0.5],
			['a', 1]
		]
	);
});

test('marks closer than a mark width take separate lanes, so none covers another', () => {
	const s = stream(
		['t'],
		[
			L('a', '2026-11-29T09:00:00Z', ['t']),
			L('b', '2026-11-29T09:02:00Z', ['t']),
			L('c', '2026-11-29T09:03:00Z', ['t']),
			L('d', '2026-11-29T11:00:00Z', ['t'])
		],
		[],
		NOW
	);
	deepEqual(
		s.bands[0].marks.map((m) => [m.ref, m.lane]),
		[
			['a', 0],
			['b', 1],
			['c', 2],
			['d', 0]
		]
	);
	equal(s.bands[0].lanes, 3);
});

test('the window is the shortest span that holds the day: an hour of activity fills the line', () => {
	const s = stream(
		['t'],
		[L('a', '2026-11-29T11:20:00Z', ['t']), L('b', '2026-11-29T11:50:00Z', ['t'])],
		[],
		NOW
	);
	equal(s.span, 1);
	deepEqual(
		s.ticks.map((t) => t.label),
		['11:00Z', '11:15Z', '11:30Z', '11:45Z', '12:00Z']
	);
	equal(s.bands[0].marks[0].x.toFixed(3), '0.333');
	equal(stream(['t'], [L('a', '2026-11-29T07:00:00Z', ['t'])], [], NOW).span, 6);
	equal(stream([], [], [], NOW).span, 1);
});

test('two face ticks inside one minute give the stream the same clock, so the same marks', () => {
	const ls = [L('a', '2026-11-29T11:20:00Z', ['t']), L('b', '2026-11-29T11:50:00Z', ['t'])];
	const t1 = Date.parse('2026-11-29T12:00:00.400Z'),
		t2 = Date.parse('2026-11-29T12:00:59.600Z');
	equal(minuteOf(t1), minuteOf(t2));
	deepEqual(stream(['t'], ls, [], minuteOf(t1)), stream(['t'], ls, [], minuteOf(t2)));
	equal(minuteOf(Date.parse('2026-11-29T12:01:00Z')) - minuteOf(t1), 60_000);
});
