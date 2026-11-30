import type { Stamp, Wish } from './types.ts';

export const STEP5 = ['heard', 'read', 'granting', 'delivered', 'agreed'] as const;
export const DONE = ['delivered', 'accepted', 'dropped', 'declined'];

export const stageOf = (s: Stamp): string =>
	s.stamp === 'result' || s.stamp === 'scoped'
		? 'granting'
		: s.stamp === 'accepted'
			? 'agreed'
			: s.stamp;
export const isDone = (w: Wish): boolean =>
	!!w.verdict || ['accepted', 'dropped', 'declined'].includes(w.state);
export const waits = (w: Wish, asks: Set<string>): boolean =>
	!isDone(w) && (w.state === 'delivered' || asks.has(w.wish));
