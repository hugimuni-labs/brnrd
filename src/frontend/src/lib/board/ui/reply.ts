// A reply to one of my messages, with no button on it (self threads/reply-gesture): a finger held still on the
// message for half a second, or swiped left across it, starts the reply. A mouse never does: holding it still and then
// dragging is how text is selected on a desktop, which has the reply control on hover or focus instead.
export const HOLD_MS = 500;
const SLOP = 10;
const SWIPE = 56;

export function replyGesture(node: HTMLElement, start: () => void) {
	let timer: ReturnType<typeof setTimeout> | undefined;
	let from: { x: number; y: number } | null = null;
	let fired = false;
	let swipe: { x: number; y: number; t: number } | null = null;
	const begin = () => {
		fired = true;
		clearTimeout(timer);
		getSelection()?.removeAllRanges();
		start();
	};
	const down = (e: PointerEvent) => {
		fired = false;
		clearTimeout(timer);
		if (e.pointerType === 'mouse' || !e.isPrimary) return;
		from = { x: e.clientX, y: e.clientY };
		timer = setTimeout(begin, HOLD_MS);
	};
	const move = (e: PointerEvent) => {
		if (from && Math.hypot(e.clientX - from.x, e.clientY - from.y) > SLOP) stop();
	};
	const stop = () => {
		clearTimeout(timer);
		from = null;
	};
	// The click and the menu that end a long press open nothing else: not the letter, not the phone's own menu. A
	// phone that raises its menu before the half second is a long press all the same.
	const swallow = (e: Event) => {
		if (!fired && e.type === 'contextmenu' && from) begin();
		if (!fired) return;
		e.preventDefault();
		e.stopPropagation();
		if (e.type === 'click') fired = false;
	};
	const touchStart = (e: TouchEvent) => {
		const p = e.touches[0];
		swipe = e.touches.length === 1 ? { x: p.clientX, y: p.clientY, t: e.timeStamp } : null;
	};
	const touchEnd = (e: TouchEvent) => {
		const s = swipe,
			p = e.changedTouches[0];
		swipe = null;
		if (fired) {
			// The finger lifts on the message: no mouse events follow to take the focus back from the box, and the
			// box is focused again inside this touch, where a phone lets its keyboard open (the timer could not).
			e.preventDefault();
			fired = false;
			start();
			return;
		}
		if (!s || !p) return;
		const left = s.x - p.clientX,
			side = Math.abs(p.clientY - s.y);
		if (left >= SWIPE && side < left / 2 && e.timeStamp - s.t < 600) begin();
	};
	const on: [string, EventListener, boolean?][] = [
		['pointerdown', down as EventListener],
		['pointermove', move as EventListener],
		['pointerup', stop],
		['pointercancel', stop],
		['pointerleave', stop],
		['click', swallow, true],
		['contextmenu', swallow, true],
		['touchstart', touchStart as EventListener],
		['touchend', touchEnd as EventListener],
		['touchcancel', () => (swipe = null)]
	];
	for (const [type, fn, capture] of on) node.addEventListener(type, fn, !!capture);
	return {
		destroy() {
			clearTimeout(timer);
			for (const [type, fn, capture] of on) node.removeEventListener(type, fn, !!capture);
		}
	};
}
