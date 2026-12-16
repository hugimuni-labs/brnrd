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

// The thread a person's letter was written to directly (not the conversation), if any.
export function routedThread(letter: Letter): string | undefined {
	if (!letter.person) return undefined;
	const threads = letter.threads ?? [];
	if (letter.to) {
		if (!letter.to.startsWith('thread:')) return undefined;
		const thread = letter.to.slice('thread:'.length);
		return thread && thread !== 'inbox' && threads.includes(thread) ? thread : undefined;
	}
	return threads.length === 1 && threads[0] !== 'inbox' ? threads[0] : undefined;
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
