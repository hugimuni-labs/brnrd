// A reply to one of my messages, with no button on it (self threads/reply-gesture): a finger swiped left across the
// message starts the reply. A long press stays the phone's own, to select and copy text out of the message; a mouse
// never swipes, and a desktop has the reply control on hover or focus instead. Only my messages take the gesture:
// given null, the action listens to nothing.
const SWIPE = 56;

export function replyGesture(node: HTMLElement, start: (() => void) | null) {
	let swipe: { x: number; y: number; t: number } | null = null;
	const touchStart = (e: TouchEvent) => {
		const p = e.touches[0];
		swipe = start && e.touches.length === 1 ? { x: p.clientX, y: p.clientY, t: e.timeStamp } : null;
	};
	const touchEnd = (e: TouchEvent) => {
		const s = swipe,
			p = e.changedTouches[0];
		swipe = null;
		if (!s || !p || !start) return;
		const left = s.x - p.clientX,
			side = Math.abs(p.clientY - s.y);
		if (left < SWIPE || side >= left / 2 || e.timeStamp - s.t >= 600) return;
		// The box is focused inside this touch, where a phone lets its keyboard open, and no mouse event that follows
		// takes the focus back.
		e.preventDefault();
		getSelection()?.removeAllRanges();
		start();
	};
	const cancel = () => (swipe = null);
	node.addEventListener('touchstart', touchStart);
	node.addEventListener('touchend', touchEnd);
	node.addEventListener('touchcancel', cancel);
	return {
		update(next: (() => void) | null) {
			start = next;
			if (!start) swipe = null;
		},
		destroy() {
			node.removeEventListener('touchstart', touchStart);
			node.removeEventListener('touchend', touchEnd);
			node.removeEventListener('touchcancel', cancel);
		}
	};
}
