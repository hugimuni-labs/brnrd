import { BASE } from './parts';
import type { Index, Letter, Thread, ThreadPart, Wish } from './types';

// Same index and thread parts as the board fixture, with fictional shop work.
const start = Date.now() - 3_600_000;
const askAt = new Date(start + 720_000).toISOString();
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
				wish: askId,
				line: askLine,
				at: askAt,
				letter: askLetterId,
				waits: 'demo'
			}
		]
	}
};
const goal = 'Saturday clinic';
const booking = 'Add Saturday slots to the booking page';
export const demoArtifacts = {
	'demo/booking-pr': {
		title: booking,
		text: 'Pull request · Booking page\n\nAdds five Saturday appointments from 9:00 to 11:00. Keeps 11:30 off the booking form for a walk-in.\n\nChecked: the weekday schedule is unchanged, booked slots disappear, and the form fits a phone screen.'
	},
	'demo/parts-checklist.md': {
		title: 'Parts checklist',
		text: 'Saturday tune-up clinic\n\n- 4 × 700c inner tubes\n- 2 × 26-inch inner tubes\n- 3 × brake cable sets\n- 2 × pairs of brake pads\n- Chain lubricant and rags'
	},
	'demo/confirmation.txt': {
		title: 'Booking confirmation copy',
		text: 'You’re booked for a Saturday tune-up. Bring your bike five minutes early and tell us what you’d like us to check.'
	}
};
const tasks = [
	{
		id: 'booking-page',
		title: 'Booking page',
		line: booking,
		message: 'Could you add our Saturday clinic to the booking page?',
		reply:
			'Five Saturday slots are ready to review. I checked the booking flow and the mobile layout.',
		state: 'delivered',
		kind: 'pr',
		ref: 'demo/booking-pr',
		result: booking
	},
	{
		id: 'workshop-supplies',
		title: 'Workshop supplies',
		line: 'Make a checklist of parts for the clinic',
		message: 'Can you make a list of parts to have ready?',
		reply: 'The checklist covers tubes, brake pads and cables for the five tune-ups.',
		state: 'accepted',
		kind: 'file',
		ref: 'demo/parts-checklist.md',
		result: 'Parts checklist'
	},
	{
		id: 'confirmation-copy',
		title: 'Confirmation copy',
		line: 'Write the confirmation for a clinic booking',
		message: 'What should the booking confirmation say?',
		reply: demoArtifacts['demo/confirmation.txt'].text,
		state: 'accepted',
		kind: 'file',
		ref: 'demo/confirmation.txt',
		result: 'Booking confirmation copy'
	},
	{
		id: 'walk-in-policy',
		title: 'Walk-in policy',
		line: 'Explain what we can fix during a walk-in',
		message: 'What can we promise for someone who drops by without a booking?',
		reply:
			'Offer a quick safety check and flat-tire repairs. Book a later slot for a full tune-up.',
		state: 'accepted',
		kind: 'letter',
		ref: '',
		result: 'Walk-in policy'
	},
	{
		id: 'booking-reminders',
		title: 'Booking reminders',
		line: 'Check Saturday reminder messages',
		message: 'Make sure the booking reminders show the right time.',
		reply:
			'I’m checking the reminder for the first Saturday slot and the reminder after a reschedule.',
		state: 'granting',
		kind: '',
		ref: '',
		result: ''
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
	const replyId = 'letter:demo:reply-' + task.id;
	const delivery = 'demo-delivery-' + task.id;
	const work: Thread = {
		id: task.id,
		title: task.title,
		status: task.state === 'accepted' ? 'settled' : 'open',
		last_at: replied,
		...(task.state === 'granting' && { strands: [{ id: 's-demo-reminders', state: 'working' }] }),
		board: {
			state:
				task.state === 'delivered' ? 'your-call' : task.state === 'accepted' ? 'settled' : 'seated',
			...(task.state === 'delivered'
				? {
						calls: [
							{
								kind: 'verdict',
								wish: wishId,
								at: replied,
								line: task.line,
								result: task.reply,
								delivery_id: delivery
							}
						]
					}
				: {})
		},
		row: [
			[wishId, task.state === 'delivered' ? 'due' : task.state === 'accepted' ? 'agreed' : 'open']
		],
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
		goal,
		line: task.line,
		state: task.state,
		origin: 'derived',
		at: opened,
		stamps: [{ stamp: task.state, at: replied }],
		letters: [messageId, replyId],
		verdict:
			task.state === 'accepted' ? { as: 'accepted', at: replied, delivery_id: delivery } : null,
		results:
			task.state === 'granting'
				? []
				: [
						{
							kind: task.kind,
							ref: task.ref || replyId,
							line: task.result,
							at: replied,
							delivered: true,
							delivery_id: delivery
						}
					]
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
			goal,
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
	goals: [
		{
			id: goal,
			stands: 'Take bookings for the Saturday tune-up clinic',
			next: 'Review the booking page and reminders',
			now: 'Check the reminder copy',
			stake: 'Know when each bike is coming in'
		}
	],
	presence: { state: 'working', now: 'Checking booking reminders' },
	threads: threads.map(({ id }) => ({ id })),
	wishes,
	parts: Object.fromEntries(Object.keys(parts).map((key) => [key, 'demo'])),
	faces: { idle: ['b-_-d'] }
};

export async function demoParts(path: string) {
	const part = parts[path.slice(BASE.length + 1).split('?')[0]];
	if (!part) throw new Error('This item is unavailable in the demo.');
	return part;
}
