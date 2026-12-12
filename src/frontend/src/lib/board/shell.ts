// The board's shell on this device (src/service-worker.ts, self threads/ios-app): registered by a signed-in cloud
// board only, so a landing visitor holds nothing, and never in dev, where vite serves modules no build names.
// The worker holds the first files of the page it installs from; the board names the rest it already loaded.
import { dev } from '$app/environment';

const IMMUTABLE = '/_app/immutable/';

export async function holdShell(): Promise<void> {
	if (dev || typeof navigator === 'undefined' || !('serviceWorker' in navigator)) return;
	if (!window.isSecureContext) return;
	try {
		await navigator.serviceWorker.register('/service-worker.js');
		const worker = (await navigator.serviceWorker.ready).active;
		const loaded = performance
			.getEntriesByType('resource')
			.map((e) => new URL(e.name))
			.filter((u) => u.origin === location.origin && u.pathname.startsWith(IMMUTABLE))
			.map((u) => u.pathname);
		worker?.postMessage({ warm: [...new Set(loaded)] });
	} catch {
		// no worker: the board works as before, only not with no network
	}
}
