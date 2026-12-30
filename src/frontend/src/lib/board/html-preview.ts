// Parse in a template so the original nodes never enter a live document.
// Rebuild the preview from an allowlist, dropping all resource URLs and author CSS.
const elements = new Set(
	'address article aside b blockquote br caption code dd details div dl dt em figcaption figure footer h1 h2 h3 h4 h5 h6 header hr i kbd li main mark nav ol p pre s samp section small span strong sub summary sup table tbody td th thead tfoot tr u ul var'.split(
		' '
	)
);
const discard = new Set(
	'script style template iframe object embed noscript button input select textarea'.split(' ')
);

export function htmlPreview(source: string): string | undefined {
	const template = document.createElement('template');
	template.innerHTML = source;
	const output = document.createElement('div');
	const parents = new WeakMap<Node, HTMLElement>([[template.content, output]]);
	const walker = document.createTreeWalker(
		template.content,
		NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT,
		{
			acceptNode(node) {
				if (
					node instanceof Element &&
					(node.namespaceURI !== 'http://www.w3.org/1999/xhtml' || discard.has(node.localName))
				) {
					return NodeFilter.FILTER_REJECT;
				}
				return NodeFilter.FILTER_ACCEPT;
			}
		}
	);
	for (let node = walker.nextNode(); node; node = walker.nextNode()) {
		const parent = parents.get(node.parentNode!)!;
		if (node instanceof Element) {
			if (!elements.has(node.localName)) {
				parents.set(node, parent);
				continue;
			}
			const element = document.createElement(node.localName);
			if (node.localName === 'details' && node.hasAttribute('open'))
				element.setAttribute('open', '');
			parent.append(element);
			parents.set(node, element);
		} else {
			parent.append(node.textContent ?? '');
		}
	}

	if (!output.textContent?.trim()) return;

	return `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body { font: 1rem/1.5 system-ui; overflow-wrap: anywhere; }
pre { white-space: pre-wrap; }
summary { cursor: pointer; min-height: 44px; }
</style>
<body>${output.innerHTML}</body>`;
}
