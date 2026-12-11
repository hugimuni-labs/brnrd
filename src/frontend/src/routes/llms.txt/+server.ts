import { searchDirectory } from '$lib/searchMetadata';

export const prerender = true;

export function GET() {
	return new Response(searchDirectory(), {
		headers: { 'content-type': 'text/plain; charset=utf-8' }
	});
}
