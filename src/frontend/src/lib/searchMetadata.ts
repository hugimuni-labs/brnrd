import queries from './searchQueries.json' with { type: 'json' };
import { SITE_ORIGIN, canonicalUrl } from './seo.ts';

const answered = queries.flatMap(({ query, page, answer, useAsDescription }) =>
	page && answer ? [{ query, page, answer, useAsDescription }] : []
);

export function searchMetadata(path: string) {
	const entries = answered.filter((entry) => entry.page === path);
	const description = (entries.find((entry) => entry.useAsDescription) ?? entries[0])?.answer;
	if (!description) return;

	return {
		description,
		application: {
			'@context': 'https://schema.org',
			'@type': 'SoftwareApplication',
			'@id': `${SITE_ORIGIN}/#software`,
			name: 'brnrd',
			description,
			featureList: entries.map(({ answer }) => answer)
		}
	};
}

export function searchDirectory(): string {
	return [
		'# brnrd',
		'',
		`> ${searchMetadata('/')?.description}`,
		'',
		'## What brnrd can help with',
		'',
		...answered.map(({ query, page, answer }) => `- [${query}](${canonicalUrl(page)}): ${answer}`),
		''
	].join('\n');
}
