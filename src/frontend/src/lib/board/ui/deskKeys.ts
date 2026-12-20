// The desktop's keyboard (self threads/desk-flow, design.md section 3). Nothing needs it; it saves reaching for the
// mouse. The list (the places column) owns Tab and the arrows; a write box owns every key but Esc.
// Every act goes through what a click does: a place's tab, an item's own click, a card's button. So a key and a click
// cannot drift apart.

export type DeskKeyContext = {
	// the key of the picked item (board.selected)
	selected: string | null;
	// something stands in the thread column, or an item is picked: Esc in the list closes it
	open: boolean;
	close: () => void;
};

const BOX = 'input, textarea, select, [contenteditable]';
const ACT: Record<string, string> = { a: 'agree', c: 'correct', r: 'answer' };

const shown = (el: Element) => (el as HTMLElement).offsetParent !== null;
const list = () => document.getElementById('overview');

export function focusList() {
	list()?.focus({ preventScroll: true });
}

// A key pressed with nothing focused, or with focus on the places column or anything in it but a box.
function inList(at: Element | null) {
	return (
		!at || at === document.body || at === document.documentElement || !!at.closest('#overview')
	);
}

// Tab and the number keys follow the rendered order: Work, Yours, then Made when shown.
function places() {
	return [...(list()?.querySelectorAll<HTMLButtonElement>('[data-phone-place]') ?? [])];
}

function items() {
	return [...(list()?.querySelectorAll<HTMLElement>('[data-key]') ?? [])].filter(shown);
}

function picked(selected: string | null) {
	return selected ? items().find((el) => el.dataset.key === selected) : undefined;
}

function focusBox(id: string) {
	const box = document.getElementById(id);
	if (!box || !shown(box)) return false;
	box.focus();
	return true;
}

// Returns true when the key was the desk's, and its default is then prevented.
export function deskKey(e: KeyboardEvent, c: DeskKeyContext): boolean {
	if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return false;
	const at = e.target instanceof Element ? e.target : null;
	if (at?.closest('dialog, .write-page, [role="menu"]')) return false;
	if (at?.closest(BOX)) {
		// Esc in a box goes back to the list, with the selection where it was
		if (e.key !== 'Escape' || !at.closest('#board')) return false;
		(at as HTMLElement).blur();
		focusList();
		return true;
	}
	if (e.key === 'Escape') {
		if (!c.open) return false;
		c.close();
		return true;
	}
	if (!inList(at)) return false;
	// a focused button in the list keeps its own Enter and Space
	const onControl = !!at?.closest('button, a, [role="button"]');
	const key = e.key;
	if (key === 'Tab' || ['1', '2', '3'].includes(key)) {
		const tabs = places();
		if (!tabs.length) return false;
		const now = Math.max(
			0,
			tabs.findIndex((t) => t.getAttribute('aria-pressed') === 'true')
		);
		const next =
			key === 'Tab' ? (now + (e.shiftKey ? tabs.length - 1 : 1)) % tabs.length : Number(key) - 1;
		if (!tabs[next]) return false;
		if (next !== now) tabs[next].click();
		focusList();
		return true;
	}
	if (key === 'ArrowDown' || key === 'ArrowUp' || key === 'j' || key === 'k') {
		const all = items();
		if (!all.length) return true;
		const now = all.findIndex((el) => el.dataset.key === c.selected);
		const down = key === 'ArrowDown' || key === 'j';
		const next =
			now < 0
				? down
					? 0
					: all.length - 1
				: Math.min(all.length - 1, Math.max(0, now + (down ? 1 : -1)));
		const el = all[next];
		if (next !== now) el.click();
		el.scrollIntoView({ block: 'nearest' });
		if (at !== list()) focusList();
		return true;
	}
	if (key in ACT && !e.shiftKey) {
		const button = picked(c.selected)?.querySelector<HTMLButtonElement>(`[data-act="${ACT[key]}"]`);
		if (!button || button.disabled) return false;
		button.click();
		return true;
	}
	if (key === '/') return focusBox('say');
	if (key === 'Enter' && !onControl) return focusBox('say');
	return false;
}
