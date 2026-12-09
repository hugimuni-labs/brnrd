import { test } from 'node:test';
import { deepEqual } from 'node:assert/strict';
import { CHAT, replyHome } from './replyBox.ts';

test('a reply on a chat message goes to the chat box and the conversation, whatever thread is open', () => {
	// setup-cli open beside the chat, nothing typed
	deepEqual(replyHome(CHAT, { thread: 'setup-cli', text: '' }), { thread: 'inbox', stash: false });
	deepEqual(replyHome(CHAT, { thread: 'inbox', text: '' }), { thread: 'inbox', stash: false });
});

test('a reply on a row of an open thread goes to that thread box', () => {
	deepEqual(replyHome('setup-cli', { thread: 'setup-cli', text: '' }), {
		thread: 'setup-cli',
		stash: false
	});
	deepEqual(replyHome('setup-cli', { thread: 'inbox', text: '' }), {
		thread: 'setup-cli',
		stash: false
	});
});

test('what was typed for the thread is set aside by a chat reply, not sent or lost', () => {
	deepEqual(replyHome(CHAT, { thread: 'setup-cli', text: 'half a thought' }), {
		thread: 'inbox',
		stash: true
	});
	// and the other way: a chat draft yields to a reply inside a thread
	deepEqual(replyHome('setup-cli', { thread: 'inbox', text: 'to the chat' }), {
		thread: 'setup-cli',
		stash: true
	});
});

test('text already in the box that takes the reply stays, and blank text sets nothing aside', () => {
	deepEqual(replyHome(CHAT, { thread: 'inbox', text: 'typing here' }), {
		thread: 'inbox',
		stash: false
	});
	deepEqual(replyHome('setup-cli', { thread: 'setup-cli', text: 'typing here' }), {
		thread: 'setup-cli',
		stash: false
	});
	deepEqual(replyHome(CHAT, { thread: 'setup-cli', text: '  \n' }), {
		thread: 'inbox',
		stash: false
	});
});
