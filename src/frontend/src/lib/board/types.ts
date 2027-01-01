// The loom's board parts as the SPA reads them (brr.loom.runtime.board.compute): an index, one part per
// thread, and beads. Shapes follow board.py; fields the board does not read are left out.

import type { View } from '../views.gen.ts';

export type Stamp = { stamp: string; at: string; ref?: string; line?: string; by?: string };
type Verdict = {
	delivery_only?: boolean;
	as: string;
	at: string;
	evidence?: string;
	writer?: string;
	id?: string;
	ref?: string;
	delivery_id?: string;
};
export type Result = {
	replaces?: string;
	decision_at?: string;
	decision?: 'agree' | 'correct';
	audience?: 'person' | `thread:${string}`;
	delivery_id?: string;
	ref?: string;
	kind?: string;
	line?: string;
	at?: string;
	delivered?: boolean;
	// the merge that made a noted result count as delivered (wishes.py): nobody handed it over
	held?: string;
	// the waiting rows a delivery named as left for later (--not-yet)
	not_yet?: number[];
	// what the wish cost, counted at delivery from the engines' records (cost.py stored())
	cost?: Cost;
};
export type Cost = {
	usage: { input: number; output: number; cache_read: number; cache_write: number };
	weighted: number;
	raw: number;
	seconds: number;
	bodies: number;
	molts?: number;
	engines: string[];
	unread: string[];
	// bodies whose engine record is gone (a reaped Codex room): named, never read as zero
	lost?: string[];
	shared: string[];
	teller?: string | null;
	threads?: string[];
	start?: string;
	end?: string;
	wish?: string;
};
type Say = { id: string; quote: string; cites: string };

// A requirement row (wish.need), as board.py's board_rows sends it.
export type Need = {
	n: number;
	words: string;
	state: 'open' | 'proposed' | 'met' | 'dropped' | 'changed';
	source?: string;
	ref?: string;
	met_by?: 'checked' | 'word';
	by_row?: number;
	// the letter the row came from, and when (12798: each letter shows what it changed)
	letter?: string;
	at?: string;
};
export type Needs = {
	total: number;
	met: number;
	open: number;
	proposed: number;
	checked?: number;
	rows: Need[];
};

export type Wish = {
	wish: string;
	line: string;
	state: string;
	origin?: string;
	thread?: string | null;
	at?: string;
	stamps: Stamp[];
	says?: Say[];
	letters?: string[];
	results?: Result[];
	verdict?: Verdict | null;
	sender?: string;
	internal_assignment?: boolean;
	// the goal it serves (wish --goal), the wish an ask unblocks, and whether a person asked for it: a say of theirs,
	// or one replying to theirs (board.py letters_of)
	goal?: string;
	parent?: string;
	yours?: boolean;
	park?: 'person' | 'stuck';
	park_phrase?: string;
	needs?: Needs | null;
	// the headline's versions, oldest first, when it changed: each with the letters of the stamp that set it
	versions?: { at: string; line: string; letters: string[] }[];
};

export type DraftComment = { id: string; body: string; at: string };
export type DeskReference = {
	kind: 'thread' | 'ask' | 'result' | 'letter' | 'review' | 'wish';
	id: string;
	thread: string;
	label: string;
};
export type DeskContext = {
	about?: DeskReference;
	answering?: string;
	armed?: string;
	delivery_id?: string;
	replying?: { id: string; line: string };
};
export type Draft = {
	desk?: DeskContext;
	id: string;
	rev: number;
	body: string;
	thread: string;
	at: string;
	comments?: DraftComment[];
};

export type MessageTiming = {
	day: string;
	intake_to_read: number | null;
	read_to_reply: number | null;
	replied: boolean;
};

type TimingStats = { n: number; median: number | null; p90: number | null };

export type DailyTiming = {
	day: string;
	messages: number;
	intake_to_read: TimingStats;
	read_to_reply: TimingStats;
};

export type Letter = {
	desk?: DeskContext;
	from_draft?: string;
	timing?: MessageTiming;
	draft_comments?: DraftComment[];
	id: string;
	at: string;
	from: string;
	to?: string;
	// absent when the letter has no words: the loom drops an empty field from a row
	body?: string;
	re?: string;
	person?: boolean;
	notice?: boolean;
	threads?: string[];
	typed_by?: string;
	answers?: string[];
	processed?: boolean;
	wishes?: { wish: string; thread?: string; line: string; state: string; stamps: Stamp[] }[];
	chatter?: string[];
	// what a body filed it as when it was neither a wish nor chatter: `silent joke`, `held …`, `correction <path>`
	triage?: string;
	// each strand that picked the letter up, first sight; a channel send's state
	shown?: { strand: string; at: string }[];
	sent?: { state: string; at: string };
	open?: boolean;
	// a letter sent from this page that the ledger has not shown yet
	pendingNote?: boolean;
	pressed_at?: string;
	// A pending letter sent while the machine was not connected: when it was last seen ('' for never).
	away?: string;
	delivery_receipt?: string;
	// a live page this letter published: one link, opened in a new tab
	page?: { url: string; name: string };
	// the files the letter carried, as the ledger stored them (board.letter_files); a picture opens at <BASE>/file/<sha>
	blobs?: { sha: string; mime: string; size: number; name?: string }[];
	wish?: string;
	verdict?: string;
	delivery_id?: string;
};

export type Call = {
	actionable?: boolean;
	ask_type?: 'action' | 'choice';
	steps?: string[];
	rec?: string;
	presentation?: string;
	// How the person answers (board-lens rule 3, board.py calls_of): absent is a reply. `choices` are the short replies
	// the resident named, one button each; `letter` is the letter the ask was asked in.
	answered_by?: string;
	choices?: string[];
	letter?: string;
	kind: 'ask' | 'verdict';
	delivery_id?: string;
	wish: string;
	line: string;
	at: string;
	// Last time the person's letter named the wish (board.py from Wish.heard_at).
	touched_at?: string;
	waits?: string;
	parent?: string;
	// What the answer holds up, and the work that keeps moving meanwhile (board.py calls_of).
	blocks?: string;
	meanwhile?: { wish: string; line: string; state: string }[];
	next?: string;
	// An ask's place in the resident's order across the board (1 first) and its one-line reason (board.py rank_asks).
	rank?: number;
	why?: string;
	ref?: string;
	result?: string;
	stale?: boolean;
	closed?: { verdict: string; letter: string; at: string };
};

export type Strand = { id: string; state?: string; body?: string };
export type Step = { text: string; wishes: string[]; receipt: string | null };

export type BoardState = 'seated' | 'your-call' | 'mine' | 'waiting' | 'quiet' | 'settled';

export type Thread = {
	computer?: { install: string; name: string; status: string };
	work?: {
		owner: string;
		line: string;
		plan: string;
		title?: string;
		kind?: string;
		red?: boolean;
	};
	activity?: Activity[];
	id: string;
	title?: string;
	status?: string;
	// the body a thread's seat pins (`body:` in threads/<id>/seat, as the seat body reads: shell/core or shell)
	seat?: string;
	blocked_on?: string;
	url?: string;
	opened_at?: string;
	last_at?: string;
	// the newest letter's time, on the index row, so the column order needs no thread part
	letter_at?: string;
	opened_for?: { wish: string }[];
	strands?: Strand[];
	steps?: Step[];
	plan?: { done: number; total: number; bytes?: number; cap?: number };
	// wish counts by state, on the index row; the rows themselves ride in the thread part
	counts?: Record<string, number>;
	// the overview's row: the newest ten wishes, oldest first, each an id and what waits on the person
	row?: [string, RowMark][];
	board?: {
		state?: BoardState;
		since?: string;
		stall?: boolean;
		red?: boolean;
		strand?: string;
		why?: string;
		waits?: boolean;
		open?: boolean;
		ready?: boolean;
		unanswered?: string[];
		calls?: Call[];
	};
};

export type ToolCall = {
	tool: string;
	at: string;
	end?: string;
	arg?: string;
	cmd?: string;
	say?: string;
	by?: string;
	failed?: boolean;
};

export type Live = {
	open: ToolCall[];
	say?: string;
	last_end?: string;
	paused?: boolean;
	paused_at?: string;
};

type Gauge = { window: string; left_pct: number; resets_at?: string; ai_credit_total?: number };
type PresenceLetter = {
	id: string;
	filed: 'wish' | 'chatter' | 'open';
	wish?: string;
	state?: string;
};
// The inbox seat. `now` is the wish line the seat moved last since it was seated (`doing` is `moved`), else the plan's
// next wish line (`plan`).
// `wait` names a park, a timer or a letter still owed, and says the next message only when nothing else will wake it.
export type Presence = {
	strand?: string;
	thread?: string;
	state?: string;
	since?: string;
	now?: string;
	doing?: string;
	step?: string;
	owed?: number;
	body?: string;
	last_body?: string;
	shell?: string;
	// the model the engine named at its first reply (claude-opus-5-5), and how the body was chosen in plain words
	model?: string;
	chosen?: string;
	// the model the previous body on the same engine and core ran, when it differs: the default moved
	model_was?: string;
	letters?: PresenceLetter[];
	letters_more?: number;
	wait?: string;
	// When the seat is starting a chosen body (a wake word, before its lease): who, on which tank, why.
	starting?: string;
};
// The bodies this install can run (snapshot.bodies): `shell` or `shell/core`, the default first.
export type Bodies = {
	unavailable?: Record<string, string>;
	models?: Record<string, string | null>;
	default?: string;
	choices?: string[];
	commands?: string[];
};
export type Fuel = {
	shell: string;
	gauges: Gauge[];
	state?: string;
	error?: string;
	// Why the shell has no usage readout (the collector's reason, shown on hover).
	reason?: string;
	// A paid tank row (the key): spent today, its daily cap when one is set, and the cap reset.
	tank?: string;
	spent_usd?: number;
	cap_usd?: number;
	resets_at?: string;
	read_at?: string;
	pace?: string;
	initiative_share?: number;
};

export type Machine = {
	id: string;
	name?: string;
	lead: boolean;
	here: boolean;
	gen?: number;
	seen?: string;
};

export type GoalAsk = { wish: string; line: string; blocks: string; waits: string; at: string };
type GoalDelivery = {
	wish: string;
	line: string;
	ref?: string;
	delivery_id?: string;
	at: string;
};
// An attempt: work linked to a goal with what it expects before it starts (board.py _attempt_rows).
// `sent` is when its work was delivered, empty until then; a delivery is shown, never counted.
export type GoalAttempt = {
	id?: string;
	wish: string;
	line: string;
	expect: string;
	by: string;
	cost: string;
	because: string;
	overdue: boolean;
	// how often its expectation was rewritten before a verdict
	moved: number;
	sent?: string;
};
// A verdict on an attempt, on its date: stop, keep or change, and whether what it expected came back.
export type GoalVerdict = {
	wish: string;
	line: string;
	expect: string;
	by: string;
	verdict: 'stop' | 'keep' | 'change' | string;
	hit: boolean;
	came: string;
	at: string;
	sent?: string;
};
// Prose from the goal file; the rest is read from the wishes linked to it (wish --goal).
export type Goal = {
	id: string;
	stands: string;
	next: string;
	now: string;
	stake: string;
	progress?: Record<string, number>;
	asks?: GoalAsk[];
	move?: { wish: string; step: string };
	blocked?: boolean;
	delivery?: GoalDelivery;
	moved?: string;
	stalled?: boolean;
	// the attempts (absent from a loom before them): every unjudged one, the last three verdicts, the count
	trying?: GoalAttempt[];
	judged?: GoalVerdict[];
	score?: { judged: number; hit: number };
	// open linked wishes with no expectation
	unexpected?: number;
};

// A wish's mark on its thread's overview row (board.py wish_rows).
export type RowMark = 'open' | 'asked' | 'due' | 'agreed';
// One line of the activity list, built by the loom from ledger facts (board.py activity_of), newest first.
export type Activity = {
	at: string;
	kind: 'delivered' | 'ask' | 'agree' | 'correct' | 'merged' | 'opened';
	line: string;
	wish?: string;
	thread?: string;
};

export type Project = {
	whole_threads?: string[];
	wishes?: string[];
	id: string;
	threads: string[];
	aim?: string;
	resources?: string[];
	goals: string[];
};
export type Index = {
	ios_alerts?: Record<string, { kind: 'ask' | 'delivery'; thread: string; wish: string }>;
	reply_times?: DailyTiming[];
	drafts?: Draft[];
	closed_drafts?: string[];
	desk_projects?: Project[];
	goals?: Goal[];
	activity?: Activity[];
	v: number;
	threads: Thread[];
	presence?: Presence;
	bodies?: Bodies;
	fuel?: Fuel[];
	// the resident's installs, the one leading inbox first (absent until a router fact is heard)
	machines?: Machine[];
	update_offer?: { opened: string; age: number; new: string; line: string };
	// rooms/ as the last reap pass measured it: count, and bytes. Absent before any pass.
	rooms?: { count: number; bytes: number };
	// the inbox mood animation and resting face
	faces?: Record<string, string[]>;
	wishes: Record<string, Record<string, number>>;
	// absent once those wishes ride in the unthreaded part; kept for an index that still sends them
	unthreaded?: Wish[];
	person: string | null;
	person_names?: Record<string, string>;
	// the channel a letter typed on the board goes out through
	via?: string | null;
	parts: Record<string, string>;
	// the patch from the previous beads hash; a client that holds `since` applies it and skips the 1 MB GET
	beads_delta?: BeadsDelta;
};

export type BeadsDelta = {
	since: string;
	hash: string;
	set: Record<string, [string | null, string | null, string | null, string | null, string]>;
	drop: string[];
};

export type ThreadPart = Partial<Thread> & {
	id: string;
	count: number;
	letters: Letter[];
	wishes: Wish[];
	tools: Record<string, ToolCall[]>;
	live: Record<string, Live>;
	more?: boolean;
	// Source letters for active asks, including older letters outside the thread history window.
	ask_sources?: Letter[];
	// each wish's ancestors up to its root, and the person letters among them (board-chain)
	chain?: Record<string, [string | null, string | null, string | null, string | null, string]>;
};

// What the board reads at once, assembled from the parts (parts.ts).
export type Model = {
	reply_times?: DailyTiming[];
	drafts?: Draft[];
	closed_drafts?: string[];
	// Painted from a cold sync before its last part arrived: some threads are still missing.
	partial?: boolean;
	desk_projects?: Project[];
	goals?: Goal[];
	activity?: Activity[];
	conversation?: [string, string][];
	threads: Thread[];
	letters: Letter[];
	byId: Map<string, Letter>;
	wishes: Wish[];
	tools: Record<string, ToolCall[]>;
	live: Record<string, Live>;
	fuel: Fuel[];
	presence?: Presence;
	bodies?: Bodies;
	machines: Machine[];
	update_offer?: Index['update_offer'];
	rooms?: { count: number; bytes: number };
	faces?: Record<string, string[]>;
	person: string | null;
	person_names?: Record<string, string>;
	via?: string | null;
	topics?: Topic[];
	// view/yours, the loom's order of his open calls (server-ui step 3); absent when the loom sends none.
	yours?: View;
	// view/work, the loom's order and sections of the threads (server-ui step 5); absent when the loom sends none.
	work?: View;
	// view/made, the loom's judged deliveries by day (server-ui step 6); absent when the loom sends none.
	made?: View;
};

export type Topic = {
	id: string;
	title?: string;
	at?: string;
	line?: string;
	entries?: number;
	cites?: string[];
	quote?: string;
};
