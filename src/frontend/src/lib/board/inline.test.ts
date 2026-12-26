import { test } from 'node:test';
import { deepEqual } from 'node:assert/strict';
import { formattedRuns } from './text.ts';
test('inline formatting preserves code, underscores, multiplication and incomplete bold', () => {
	for (const text of ['__init__', '__x__', 'a ** b', '**unfinished preview'])
		deepEqual(formattedRuns(text), [{ kind: 'text', text }]);
	deepEqual(formattedRuns('`**`'), [{ kind: 'code', text: '**' }]);
	deepEqual(formattedRuns('**bold** and `__init__`'), [
		{ kind: 'bold', text: 'bold' },
		{ kind: 'text', text: ' and ' },
		{ kind: 'code', text: '__init__' }
	]);
});

test('links compose with bold labels and surrounding bold; code never creates links', () => {
	for (const text of ['[**name**](https://example.test)', '**[name](https://example.test)**'])
		deepEqual(formattedRuns(text), [{ kind: 'bold', text: 'name', href: 'https://example.test' }]);
	deepEqual(formattedRuns('`[name](https://example.test)`'), [
		{ kind: 'code', text: '[name](https://example.test)' }
	]);
});
