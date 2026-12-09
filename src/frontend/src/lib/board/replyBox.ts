// A reply opens where the message lives (self threads/reply-home): a message in the chat is answered in the chat's own
// box and goes to the conversation; a row inside an open thread is answered in that thread's box. The draft slot is
// one, so a reply that moves to another box first sets aside what was typed in the box it leaves.
export const CHAT = 'inbox';

export type ReplyHome = {
	// the thread whose box takes the quoted line and the focus, and where the send goes ('inbox' is the conversation)
	thread: string;
	// text typed for another thread stands in the draft slot: keep it on that thread's shelf, then take the slot
	stash: boolean;
};

// `from`: where the message lives (CHAT for a chat message, else the thread id of the row).
// `draft`: the slot as it stands, its thread already resolved (the draft's own, else the one on the screen).
export function replyHome(from: string, draft: { thread: string; text: string }): ReplyHome {
	return { thread: from, stash: !!draft.text.trim() && draft.thread !== from };
}
