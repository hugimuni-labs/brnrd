import { BASE } from './parts';
import type { Index, Letter, Thread, ThreadPart, Wish } from './types';

// Same index and thread parts as the board fixture, with fictional shop work.
const start = Date.now() - 3_600_000;
const askAt = new Date(start + 480_000).toISOString();
const askLine = 'Should we keep the last slot for walk-ins?';
const askId = 'w-demoshopslot';
const askLetterId = 'letter:demo:walk-ins';
const inbox: Thread = {
	id: 'inbox',
	title: 'Main conversation',
	status: 'open',
	last_at: askAt,
	board: {
		calls: [
			{
				kind: 'ask',
				actionable: true,
				ask_type: 'choice',
				wish: askId,
				line: askLine,
				at: askAt,
				letter: askLetterId,
				waits: 'demo'
			}
		]
	}
};
const tasks = [
	{
		id: 'saturday-tune-ups',
		title: 'Saturday tune-up clinic',
		line: 'Draft a plan for six tune-ups on Saturday',
		message: 'Could you put together a schedule for our Saturday tune-up clinic?',
		reply:
			'I can fit six bikes into the morning. I left fifteen minutes between bookings for repairs that run long.',
		state: 'delivered'
	},
	{
		id: 'workshop-supplies',
		title: 'Workshop supplies',
		line: 'Make a checklist of parts for the clinic',
		message: 'Can you make a list of parts to have ready?',
		reply:
			'I started with tubes, brake pads and cables. I’ll group the list by the repairs we expect.',
		state: 'granting'
	},
	{
		id: 'shop-window-sign',
		title: 'Shop window sign',
		line: 'Write a short sign for the clinic',
		message: 'Write a sign that lets people know what to bring.',
		reply: 'The sign asks people to bring their bike and tell us about any issues when they book.',
		state: 'accepted'
	}
] as const;

const parts: Record<string, Index | ThreadPart | Letter[]> = {};
const threads = [inbox];
const letters: Letter[] = [];
const wishes: Index['wishes'] = {};

for (const [i, task] of tasks.entries()) {
	const opened = new Date(start + i * 120_000).toISOString();
	const replied = new Date(start + i * 120_000 + 60_000).toISOString();
	const wishId = 'w-' + task.id.replaceAll('-', '') + '000';
	const messageId = 'letter:demo:' + task.id;
	const replyId = 'demo-reply/' + task.id;
	const work: Thread = {
		id: task.id,
		title: task.title,
		status: task.state === 'accepted' ? 'settled' : 'open',
		last_at: replied,
		board: {
			state:
				task.state === 'delivered' ? 'your-call' : task.state === 'accepted' ? 'settled' : 'mine',
			...(task.state === 'delivered'
				? { calls: [{ kind: 'verdict', wish: wishId, at: replied, line: task.line }] }
				: {})
		},
		row: [[wishId, task.state === 'delivered' ? 'asked' : 'open']],
		counts: { [task.state]: 1 }
	};
	const exchange: Letter[] = [
		{
			id: messageId,
			at: opened,
			from: 'person:demo',
			person: true,
			body: task.message,
			threads: ['inbox', task.id],
			answers: [replyId],
			processed: true
		},
		{
			id: replyId,
			at: replied,
			from: 'demo-resident',
			to: 'thread:inbox',
			body: task.reply,
			re: messageId,
			threads: ['inbox', task.id]
		}
	];
	const wish: Wish = {
		wish: wishId,
		thread: task.id,
		line: task.line,
		state: task.state,
		origin: 'derived',
		at: opened,
		stamps: [{ stamp: task.state, at: replied }],
		letters: [messageId, replyId],
		verdict: task.state === 'accepted' ? { as: 'accepted', at: replied } : null,
		results:
			task.state === 'granting'
				? []
				: [{ kind: 'letter', ref: replyId, line: task.reply, at: replied, delivered: true }]
	};
	threads.push(work);
	wishes[task.id] = work.counts!;
	letters.push(...exchange);
	parts['thread/' + task.id] = {
		...work,
		count: exchange.length,
		letters: exchange,
		wishes: [wish],
		tools: {},
		live: {}
	};
}
letters.push({
	id: askLetterId,
	at: askAt,
	from: 'demo-resident',
	to: 'thread:inbox',
	body:
		'**One slot left**\n\nThe first five tune-ups fit before lunch. The last slot could stay open for someone who drops by with a flat tire.\n\n' +
		askLine,
	threads: ['inbox']
});
parts['thread/inbox'] = {
	...inbox,
	count: letters.length,
	letters,
	wishes: [
		{
			wish: askId,
			thread: 'inbox',
			line: askLine,
			state: 'heard',
			yours: true,
			sender: 'resident',
			at: askAt,
			stamps: [{ stamp: 'heard', at: askAt }],
			letters: [askLetterId]
		}
	],
	tools: {},
	live: {}
};
parts['conversation/0'] = letters;
parts.index = {
	v: 1,
	person: 'demo',
	person_names: { demo: 'You' },
	threads,
	wishes,
	parts: Object.fromEntries(Object.keys(parts).map((key) => [key, 'demo'])),
	faces: { idle: ['b-_-d'] }
};

export async function demoParts(path: string) {
	const part = parts[path.slice(BASE.length + 1).split('?')[0]];
	if (!part) throw new Error('This item is unavailable in the demo.');
	return part;
}
