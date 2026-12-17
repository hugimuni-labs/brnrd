// The composer's second switch: with a thread open on the desk (the thread column beside the chat), the box still
// says "to brnrd" and offers the open thread beside it. A press aims the box at that thread; a press again (or on
// "to brnrd") brings it back. It never switches by itself. The engine is shown because a letter wakes a body and
// costs fuel, read from the thread's seat pin (`body:`) and falling back to the body that last held the thread.
export type DeskSwitch = { thread: string; engine: string; pressed: boolean };

export function engineWord(body: string | undefined): string {
	// A body label may name its tank (`claude/opus@key`): the engine word is the model alone.
	const label = String(body ?? '')
		.trim()
		.replace(/@[^/@]+$/u, '');
	if (!label) return '';
	const cut = label.lastIndexOf('/');
	return (cut >= 0 ? label.slice(cut + 1) : label).trim();
}

export function deskSwitch({
	openThread,
	boxThread,
	replying,
	answering,
	armed,
	pressedThread,
	seat,
	strands
}: {
	openThread?: string | null;
	boxThread?: string;
	replying?: boolean;
	answering?: string | null;
	armed?: string | null;
	pressedThread?: string;
	seat?: string;
	strands?: { body?: string }[];
}): DeskSwitch | null {
	if (!openThread || openThread === 'inbox' || openThread === boxThread) return null;
	if (replying || answering || armed) return null;
	const body = seat || (strands?.length ? strands[strands.length - 1]?.body : '') || '';
	return { thread: openThread, engine: engineWord(body), pressed: pressedThread === openThread };
}

export function switchLabel(s: DeskSwitch): string {
	return s.engine ? `to ${s.thread} · ${s.engine}` : `to ${s.thread}`;
}

// The text nearest the cursor names the place a typed letter goes: the open thread only while the switch is pressed.
export function composerPlaceholder(s: DeskSwitch | null): string {
	return s?.pressed ? `write to ${s.thread}…` : 'write to brnrd…';
}
