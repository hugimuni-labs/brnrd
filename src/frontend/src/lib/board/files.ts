// Files on a letter (self threads/web-files): picked or pasted in the write box, put with POST <BASE>/files before
// the letter, which then names them by the tokens the server answered. Both boards take the same 10 MB a file: the
// cap the cloud's attachment route already holds a Telegram picture to.
export const FILE_MAX = 10 * 1024 * 1024;
export const FILES_MAX = 10;

export type Attached = { id: string; file: File; url: string };
export type Thumb = { url: string; name: string; image: boolean; size?: number };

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

/** The files a letter carried as the ledger holds them, after a reload or from another device: each at
 * `<base>/file/<sha>`, a picture drawn, anything else named. Bytes the server cannot give fall back to the label. */
export function blobThumbs(
	blobs: { sha: string; mime: string; size: number; name?: string }[] | undefined,
	base: string
): Thumb[] {
	return (blobs ?? [])
		.filter((f) => /^[0-9a-f]{64}$/.test(f.sha))
		.map((f) => ({
			url: `${base}/file/${f.sha}${f.name ? `?name=${encodeURIComponent(f.name)}` : ''}`,
			name: f.name || label(f.mime, f.size),
			image: f.mime.startsWith('image/'),
			size: f.size
		}));
}

/** `picture · 247 KB`: what a file is, when its bytes cannot be shown. */
export function label(mime: string, size: number): string {
	const what = mime.startsWith('image/') ? 'picture' : mime.startsWith('video/') ? 'video' : 'file';
	if (!size) return what;
	const kb = size / 1024;
	return `${what} · ${kb < 1024 ? `${Math.max(1, Math.round(kb))} KB` : `${(kb / 1024).toFixed(1)} MB`}`;
}
