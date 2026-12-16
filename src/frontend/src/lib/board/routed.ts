// Letters the person wrote straight to a thread from the board, and the thread's answer to each: the main
// conversation shows them as one line each ("you to <thread>: <first words>", then the thread's answer under it),
// and a click opens the thread.
import type { Letter } from './types.ts';

export const firstWords = (body: string | undefined, max = 80): string => {
	const text = String(body ?? '')
		.replace(/\s+/g, ' ')
		.trim();
	return text.length > max ? text.slice(0, max - 1).trimEnd() + '…' : text;
};

// The thread a person's letter was written to directly (not the conversation), if any. A letter that also sits in
// the conversation (threads holding inbox as well) is the ordinary chat rendering, not a routed line.
export function routedThread(letter: Letter): string | undefined {
	if (!letter.person) return undefined;
	const threads = letter.threads ?? [];
	if (threads.length !== 1) return undefined;
	const thread = threads[0];
	if (!thread || thread === 'inbox') return undefined;
	if (letter.to && letter.to !== 'thread:' + thread) return undefined;
	return thread;
}

const names = (re: string | undefined, id: string): boolean =>
	!!re && (re === id || re === 'letter:' + id || 'letter:' + re === id);

export type RoutedPair = { letter: Letter; thread: string; answer?: Letter };

// The person's direct thread letters paired with the thread's answer: the first resident letter that names it
// by `re` (a loom notice or another person letter is not an answer).
export function routedPairs(letters: Letter[]): { pairs: RoutedPair[]; shown: Set<string> } {
	const pairs: RoutedPair[] = [];
	const shown = new Set<string>();
	for (const letter of letters) {
		const thread = routedThread(letter);
		if (!thread) continue;
		const answer = letters.find(
			(l) => names(l.re, letter.id) && !l.person && !l.notice && l.from !== 'loom'
		);
		pairs.push(answer ? { letter, thread, answer } : { letter, thread });
		shown.add(letter.id);
		if (answer) shown.add(answer.id);
	}
	return { pairs, shown };
}

export const routedLine = (thread: string, letter: Letter): string =>
	`you to ${thread}: ${firstWords(letter.body)}`;
