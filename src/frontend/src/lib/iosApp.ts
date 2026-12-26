// BoardHost injects this bridge before the WebView runs any page scripts.
export function iosApp() {
	return (globalThis as typeof globalThis & { brnrdApp?: { settings: () => void } }).brnrdApp;
}

export function pairingFlow() {
	if (typeof window === 'undefined') return false;
	const { pathname, search } = window.location;
	const pairing =
		/^\/connect\/[^/]+\/?$/.test(pathname) ||
		(pathname === '/login' && new URLSearchParams(search).get('next')?.startsWith('/connect/'));
	try {
		if (pairing) window.sessionStorage.setItem('brnrd-pairing-flow', '1');
		return window.sessionStorage.getItem('brnrd-pairing-flow') === '1';
	} catch {
		return Boolean(pairing);
	}
}

export function purchaseHidden() {
	return pairingFlow() || Boolean(iosApp());
}
