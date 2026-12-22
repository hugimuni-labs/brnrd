import { test } from 'node:test';
import { deepEqual } from 'node:assert/strict';
import { inlineRuns } from './text.ts';
test('inline formatting preserves code, underscores, multiplication and incomplete bold', () => {
	for (const text of ['__init__', '__x__', 'a ** b', '**unfinished preview'])
		deepEqual(inlineRuns(text), [{ kind: 'text', text }]);
	deepEqual(inlineRuns('`**`'), [{ kind: 'code', text: '**' }]);
	deepEqual(inlineRuns('**bold** and `__init__`'), [
		{ kind: 'bold', text: 'bold' },
		{ kind: 'text', text: ' and ' },
		{ kind: 'code', text: '__init__' }
	]);
});
