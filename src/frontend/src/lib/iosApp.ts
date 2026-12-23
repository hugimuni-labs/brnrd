// BoardHost injects this bridge before the WebView runs any page scripts.
export function iosApp() {
	return (globalThis as typeof globalThis & { brnrdApp?: { settings: () => void } }).brnrdApp;
}
