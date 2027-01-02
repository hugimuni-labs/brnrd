import { resultStrip } from './calls.ts';
import type { Entry } from './desk.ts';

const kinds: Record<string, string> = {
	pr: 'Pull request',
	change: 'Pull request',
	ci: 'Build',
	doc: 'Document',
	file: 'File',
	box: 'File',
	host: 'Local file',
	letter: 'Letter',
	text: 'Answer',
	url: 'Link',
	link: 'Link',
	picture: 'Image',
	answer: 'Answer',
	report: 'Report'
};

export function artifact(e: Entry) {
	const kind = e.result?.kind;
	const strip = resultStrip(e.result, e.call);
	if (strip?.kind === 'picture') return 'Image';
	return kinds[kind || strip?.kind || ''] || 'Delivery';
}

// Keep raw text for detail and search. Never promote a command or a ledger key to a heading.
export function shortName(line?: string) {
	const text = line
		?.trim()
		.split(/\n|[.!] |(?<=\?)\s+| — | · /)[0]
		?.trim();
	if (
		!text ||
		/(?:\b(?:w-|s-[\w]+-|draft-)[\w-]+\b|wish\.result:|letter:|thread:|https?:|brnrd runtime|--\w+|`|^[$#>]|^(?:please |run |execute |open (?:the |your )|click |tap |go to |follow these |step \d|\d+[.)] |copy |paste |type |in (?:your )?terminal|npm |git |gh |curl |sudo ))/i.test(
			text
		)
	)
		return '';
	return text.length <= 68
		? text
		: text
				.slice(0, 65)
				.replace(/\s+\S*$/, '')
				.replace(/\s+(and|or|the|to|a|with|for|on|in|of)$/i, '') + '…';
}

// Calls have no deadline field on historical boards. Quote only a stated due date,
// never the date the request was raised or a date mentioned in its evidence.
export function deadline(e: Entry) {
	if (e.kind !== 'ask') return;
	return [e.label, e.call?.why, ...(e.call?.steps ?? [])]
		.join('\n')
		.match(
			/\b(?:by|before|due|deadline)\s*:?\s*(?:\d{4}-\d\d-\d\d|\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*(?: \d{4})?)(?:[ T]\d\d?:\d\d(?::\d\d)?(?: ?(?:Z|UTC|GMT|[+-]\d\d:?\d\d))?)?/i
		)?.[0];
}

export function requestContext(e: Entry) {
	const choices = e.call?.choices?.filter((choice) => shortName(choice) === choice);
	const summary =
		choices?.length &&
		choices.length === e.call?.choices?.length &&
		choices.join(' / ').length <= 42
			? choices.join(' / ')
			: e.call?.choices?.length
				? e.call.choices.length + ' choices'
				: shortName(e.call?.why);
	return [deadline(e), summary].filter(Boolean).join(' · ');
}

export function urgent(e: Entry) {
	return (
		e.kind === 'ask' &&
		(!!deadline(e) || /\b(urgent|overdue|today|tomorrow)\b/i.test([e.label, e.call?.why].join(' ')))
	);
}

const day = new Intl.DateTimeFormat('en-GB', {
	day: 'numeric',
	month: 'short',
	year: 'numeric',
	timeZone: 'UTC'
});
export function deskDate(at: string) {
	const time = Date.parse(at);
	return Number.isFinite(time) ? day.format(time) : '';
}

// Keep the original in History. Only elide a whole sentence already visible in the heading.
export function detailText(title: string, line: string) {
	if (line === title) return '';
	if (!line.startsWith(title) || title.endsWith('…')) return line;
	const tail = line.slice(title.length);
	if (title.endsWith('?') && /^\s/.test(tail)) return tail.trimStart();
	return /^[.!](?:\s|$)/.test(tail) ? tail.slice(1).trimStart() : line;
}

export function evidenceLabel(ref: string, host?: string) {
	const pr = ref.match(/^https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/pull\/(\d+)\/?$/);
	return pr ? pr[1] + ' #' + pr[2] : host || ref;
}
