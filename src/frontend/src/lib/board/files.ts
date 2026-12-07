// Files on a letter (self threads/web-files): picked or pasted in the write box, put with POST <BASE>/files before
// the letter, which then names them by the tokens the server answered. Both boards take the same 10 MB a file: the
// cap the cloud's attachment route already holds a Telegram picture to.
export const FILE_MAX = 10 * 1024 * 1024;
export const FILES_MAX = 10;

export type Attached = { id: string; file: File; url: string };
export type Thumb = { url: string; name: string; image: boolean };

export function tooBig(file: { name: string; size: number }): string {
	if (file.size <= FILE_MAX) return '';
	const mb = (file.size / (1024 * 1024)).toFixed(1);
	return `${file.name || 'that file'} is ${mb} MB: a file is at most ${FILE_MAX / (1024 * 1024)} MB`;
}

// A pasted screenshot comes as image.png from every browser: give it the time, so two in one letter differ.
export function pastedName(file: File, now = new Date()): string {
	if (file.name && file.name !== 'image.png') return file.name;
	const ext = (file.type.split('/')[1] || 'png').replace('jpeg', 'jpg');
	return `screenshot-${now.toISOString().slice(0, 19).replace(/[T:]/g, '-')}.${ext}`;
}

/** Put one file; its token, or an Error whose message is the server's own words. */
export async function putFile(base: string, file: File, fetchImpl: typeof fetch = fetch) {
	const r = await fetchImpl(`${base}/files?name=${encodeURIComponent(file.name)}`, {
		method: 'POST',
		headers: { 'Content-Type': file.type || 'application/octet-stream' },
		body: file
	});
	const j = await r.json().catch(() => ({}));
	if (!r.ok || typeof j.file !== 'string')
		throw new Error(
			`not sent: ${file.name}: ` + (j.error || j.detail || `the server said ${r.status}`)
		);
	return j.file as string;
}

/** The pictures a letter sent from this page carried. The cloud's answer is the tail of the ledger id. */
export function thumbsFor(sent: Map<string, Thumb[]>, id: string): Thumb[] {
	const exact = sent.get(id);
	if (exact) return exact;
	for (const [key, thumbs] of sent) if (id.endsWith(':' + key)) return thumbs;
	return [];
}
