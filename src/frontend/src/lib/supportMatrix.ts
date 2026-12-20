import catalog from './supportCatalog.json' with { type: 'json' };

// Product support data used by brnrd.dev's landing.
//
// There are two different facts here, and the landing must not collapse them:
//
// 1. the backend's six platform-level deployment statuses (`DOORS`), fetched
//    from `/v1/stats/support`; and
// 2. the way a human can actually reach a resident (`REACH_GROUPS`).
//
// Those are not the same taxonomy. Telegram deliberately appears twice in
// the reach model: once as brnrd.dev's shared hosted identity and once as a
// bot token the operator owns and wires directly to the local loom. Signal
// is local/BYO only. GitHub and Slack are app-shaped integrations. The web
// dashboard is a control surface, not a chat connector. Keeping those shapes
// separate is the point of this file: a provider logo is not an architecture.

export type DoorStatus = 'live' | 'soon' | 'ready';

export interface DoorMeta {
	slug: string;
	label: string;
	tag?: string;
	/** 'mono' = a plain text glyph tile (no clean vendored mark exists);
	 * anything else names the inline SVG this shelf renders for it. */
	icon:
		| 'claude'
		| 'codex-mono'
		| 'grok-mono'
		| 'vibe-mono'
		| 'telegram'
		| 'slack-mono'
		| 'github'
		| 'dashboard'
		| 'whatsapp'
		| 'signal';
}

// Popularity order: Claude, Codex, Grok, Mistral Vibe. Not a quality
// ranking and not cost — class and cost_rank stay on the profiles.
// Display metadata decorates the generated catalog; unknown shells stay visible.
export const SHELLS: DoorMeta[] = catalog.shells.map((row) => ({
	slug: row.slug,
	label: row.label,
	icon:
		(
			{ claude: 'claude', codex: 'codex-mono', grok: 'grok-mono', vibe: 'vibe-mono' } as Record<
				string,
				DoorMeta['icon']
			>
		)[row.slug] ?? 'dashboard'
}));
export const DOORS: DoorMeta[] = catalog.doors.map((row) => ({
	...row,
	icon:
		(
			{
				telegram: 'telegram',
				slack: 'slack-mono',
				github: 'github',
				dashboard: 'dashboard',
				whatsapp: 'whatsapp',
				signal: 'signal'
			} as Record<string, DoorMeta['icon']>
		)[row.slug] ?? 'dashboard'
}));

export type ReachBadge = 'live' | 'coming' | 'byo' | 'checking';
export type ReachStatusMode = 'hosted' | 'byo';

export interface ReachSurface {
	/** Unique because one platform can legitimately appear more than once. */
	id: string;
	label: string;
	detail: string;
	icon: DoorMeta['icon'];
	/** Platform status to consult when brnrd.dev owns/mediates the identity. */
	doorSlug?: string;
	statusMode: ReachStatusMode;
	loomConnector: boolean;
	platformSlug: string;
	heroLabel?: string;
	diagramLabel?: string;
}

export interface ReachGroup {
	slug: 'hosted' | 'apps' | 'byo' | 'control';
	label: string;
	description: string;
	surfaces: ReachSurface[];
}

/**
 * The landing's user-facing reach model.
 *
 * This intentionally does not mirror DOORS one-for-one. DOORS is a backend
 * deployment roster; this is the topology a visitor needs in order to choose
 * how to reach their resident.
 */
export const REACH_GROUPS = catalog.reachGroups as ReachGroup[];

export const HOSTED_REACH_NAMES = catalog.copy.hostedReachNames;
export function joinOr(names: readonly string[]): string {
	return names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names.at(-1)}` : names.join('');
}

export const SHELL_SUMMARY = `Bundled coding-agent shells: ${catalog.shells.map((row) => row.label).join(', ')}. Sign in to at least one on the machine that runs brnrd.`;

/** Describe only the routes for the named platform, from the shared topology. */
export function reachSummary(slug: string): string {
	return REACH_GROUPS.flatMap((group) => group.surfaces)
		.filter((surface) => surface.doorSlug === slug || surface.id === `${slug}-byo`)
		.map((surface) => surface.detail + (surface.loomConnector ? '' : ' Not yet a loom connector.'))
		.join(' ');
}

interface SupportMatrixResponse {
	doors: Array<{ slug: string; status: string }>;
}

/** Fetches `/v1/stats/support` and returns a slug → status map, or `null`
 * on any failure. A garbage status from a future backend rollout is dropped
 * rather than passed through. */
export async function fetchDoorStatus(
	fetcher: typeof fetch = fetch
): Promise<Map<string, DoorStatus> | null> {
	try {
		const resp = await fetcher('/v1/stats/support');
		if (!resp.ok) return null;
		const data = (await resp.json()) as SupportMatrixResponse;
		if (!Array.isArray(data?.doors)) return null;
		const statuses = new Map<string, DoorStatus>();
		for (const entry of data.doors) {
			if (typeof entry?.slug !== 'string') continue;
			if (entry.status !== 'live' && entry.status !== 'soon' && entry.status !== 'ready') continue;
			statuses.set(entry.slug, entry.status);
		}
		return statuses;
	} catch {
		return null;
	}
}

export interface DoorRow extends DoorMeta {
	/** `null` = no confirmed status yet (still loading, or the fetch failed). */
	status: DoorStatus | null;
}

/** Joins the static backend roster with a fetched status map. */
export function doorRows(statuses: Map<string, DoorStatus> | null): DoorRow[] {
	return DOORS.map((door) => ({
		...door,
		status: statuses?.get(door.slug) ?? null
	}));
}

/**
 * Translate implementation/deployment state into the vocabulary a visitor
 * actually needs on the landing.
 *
 * `ready` is intentionally not exposed. Internally it means "gate code is
 * shipped but brnrd.dev has no confirmed identity for it"; to a visitor that
 * still means "you cannot use the hosted route yet", i.e. coming. BYO routes
 * do not consult hosted status at all because brnrd.dev is not in that path.
 */
export function reachBadge(
	surface: ReachSurface,
	statuses: Map<string, DoorStatus> | null
): ReachBadge {
	if (surface.statusMode === 'byo') return 'byo';
	if (!surface.doorSlug) return 'coming';
	const status = statuses?.get(surface.doorSlug) ?? null;
	if (status === null) return 'checking';
	return status === 'live' ? 'live' : 'coming';
}
