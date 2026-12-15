import { INSTALL_LINE } from './install.ts';
import { SHELL_SUMMARY, reachSummary } from './supportMatrix.ts';

export type SearchTopicSection = {
	heading: string;
	paragraphs: string[];
	bullets?: string[];
	comparison?: { tool: string; url: string; workflow: string }[];
};

export type SearchTopic = {
	slug: string;
	title: string;
	description: string;
	kicker: string;
	lede: string;
	relationship?: string;
	sections: SearchTopicSection[];
};

export const SEARCH_TOPICS: SearchTopic[] = [
	{
		slug: 'run-coding-agents-overnight',
		title: 'Run Claude Code or Codex overnight on your own machine',
		description:
			'Hand off a scoped coding job, leave your machine awake, and review the result in the morning. Here is what to send and what to check.',
		kicker: 'workflow',
		lede: 'To run Claude Code or Codex overnight with brnrd, leave your Mac or Linux machine awake and online, and send one job before you go. brnrd runs the coding tool you signed in to on that machine and replies in the conversation where you sent the work.',
		relationship:
			'Before leaving it overnight, try a small job that changes no files and check that the reply reaches your chat.',
		sections: [
			{
				heading: '1. Set up the machine',
				paragraphs: [
					SHELL_SUMMARY,
					'Install git and sign in to a bundled coding-agent CLI on the machine that will do the work. Run the following in a terminal.',
					INSTALL_LINE,
					'Then run brnrd setup, choose your coding tool, and pair the place you want to send the job from, such as Telegram. If the shell cannot find brnrd after install, open a new terminal and try again.',
					'From the project checkout, run brnrd add. For a GitHub pull request, use a checkout with a GitHub origin and sign in to gh on that machine with access to push a branch and open a pull request.',
					'Plug the machine in and turn off automatic system sleep for the night. Leave a laptop lid open. The display can go dark, and you can close the terminal once setup is complete.'
				]
			},
			{
				heading: '2. Send one job with a finish condition',
				paragraphs: [
					'You can send the job before bed. Name the repo, the change, the checks to run, and what you want back. For example, for an app that uses Zod and npm:',
					'“In the dashboard repo, update Zod to the latest patch in its current minor version. Change only the dependency and lockfile. Run npm test. If it passes, open a pull request with the old and new versions and the test result, then send me the link here. Leave the PR open for my review. If the tests fail or the update needs other changes, stop and tell me what failed.”'
				]
			},
			{
				heading: '3. Check the result in the morning',
				paragraphs: [
					'Open the conversation where you sent the job. If it contains a pull request link, open the diff, check that only the requested files changed, and read the reported test result and any GitHub checks before you merge.',
					'If there is no pull request, read the latest reply. Look for an unanswered question, an interruption, or a test failure.'
				]
			},
			{
				heading: 'Three things that can stop the run',
				paragraphs: [
					'The machine sleeps or goes offline. The local process can be suspended or interrupted. Get the machine back online and check the conversation and repo for where it stopped before asking it to continue.',
					'A decision needs you. brnrd can send a question to your connected chat and wait. Reply there so it has your answer when it continues. If you leave the question until morning, the work that depends on it waits too.',
					'Your coding plan hits a usage limit. Run brnrd plan-check before bed to see the remaining session and weekly quota and reset times for your signed-in tool. If the tool runs out, work can pause until the limit resets, which may be after morning.'
				]
			}
		]
	},
	{
		slug: 'what-is-an-ai-harness',
		title: 'What is an AI harness?',
		description:
			'An AI harness is the execution layer around a model: tools, repository access, context, permissions, loops, and receipts that turn inference into useful work.',
		kicker: 'concept',
		lede: 'A model can generate tokens. A harness gives those tokens somewhere to act. In coding systems, the harness is the runtime that lets a model inspect a repository, edit files, run commands, call tools, keep a task loop moving, and return evidence of what happened.',
		sections: [
			{
				heading: 'Model, agent, harness: three different layers',
				paragraphs: [
					'A model is the underlying inference system. An agent is the goal-directed behavior produced when a model can observe, decide, act, and iterate. A harness is the software environment that makes those actions concrete and bounded.',
					'CLI coding agents such as Codex CLI and Claude Code therefore behave as harnesses as well as agents: they package model access together with shell execution, repository context, permissions, tool protocols, and an interaction loop.'
				],
				bullets: [
					'model: generates and reasons over tokens',
					'agent: pursues a task across multiple observations and actions',
					'harness: supplies tools, environment, policy, context and execution mechanics'
				]
			},
			{
				heading: 'Why the distinction matters',
				paragraphs: [
					'If you treat the model as the whole product, changing models looks like changing systems. If you separate the harness, the model becomes one component inside a larger execution topology. That makes portability, local execution, auditability and orchestration easier to reason about.',
					'brnrd sits one layer above individual coding harnesses. The resident keeps continuity and routing while bounded work still runs through the agent CLI already installed on the user’s machine.'
				]
			}
		]
	},
	{
		slug: 'ai-harness-vs-coding-agent',
		title: 'AI harness vs coding agent',
		description:
			'A coding agent describes goal-directed behavior; an AI harness describes the execution environment that gives the agent tools, context, permissions and a loop.',
		kicker: 'concept',
		lede: 'The terms overlap because modern coding products often ship both at once. The useful distinction is behavioral versus infrastructural: “agent” describes what the system does, while “harness” describes the machinery that lets it do it.',
		sections: [
			{
				heading: 'When “agent” is the better word',
				paragraphs: [
					'Use agent when you are talking about delegated intent: fix this bug, investigate that failure, review this pull request, or keep working until tests pass. The emphasis is autonomy across a sequence of decisions.',
					'Two products can expose very different harnesses while still presenting a similar coding-agent experience.'
				]
			},
			{
				heading: 'When “harness” is the better word',
				paragraphs: [
					'Use harness when the important question is how the work is executed: which tools exist, where commands run, what context is loaded, what approvals are required, how files are changed, and what evidence returns.',
					'That distinction becomes especially useful when composing systems. brnrd does not try to replace every coding harness with another one; it coordinates persistent identity, project context and remote reach above harnesses such as Codex CLI and Claude Code.'
				]
			}
		]
	},
	{
		slug: 'codex-cli-vs-claude-code',
		title: 'Codex CLI vs Claude Code: think in harnesses, not winners',
		description:
			'Codex CLI and Claude Code are both coding-agent harnesses. Compare them by execution model, tool behavior, context, policy and fit rather than treating one as a universal winner.',
		kicker: 'comparison',
		lede: 'Codex CLI and Claude Code occupy the same broad category: model-backed coding harnesses that can inspect a project, edit files, run commands and iterate on a task. The more durable architectural question is not which name wins, but how tightly your workflow depends on either one.',
		sections: [
			{
				heading: 'Compare the harness contract',
				paragraphs: [
					'For serious use, compare the surfaces around the model: how repository instructions are discovered, how approvals work, which tools are exposed, how sessions resume, how shell commands are represented, and how well the agent fits your existing development environment.',
					'Model quality matters, but the harness determines much of the day-to-day ergonomics and operational safety.'
				]
			},
			{
				heading: 'Avoid turning a workflow into a vendor-shaped room',
				paragraphs: [
					'If project state, routing and remote control live entirely inside one CLI’s session format, switching harnesses becomes expensive. A harness-agnostic layer keeps higher-level continuity outside any one provider.',
					'brnrd follows that topology: the resident owns durable continuity and dispatch, while the selected coding harness remains the bounded execution engine on the local machine.'
				]
			}
		]
	},
	{
		slug: 'persistent-coding-agents',
		title: 'Persistent coding agents without a permanently running model',
		description:
			'Persistence does not require keeping an LLM process alive. Durable state can preserve project knowledge, unfinished work, routing and receipts between bounded agent runs.',
		kicker: 'architecture',
		lede: 'A coding agent is often treated as a session: start a CLI, give it context, finish a task, lose the conversational state. Persistence is a different property. It can live in durable project state while model processes wake only when there is work to do.',
		sections: [
			{
				heading: 'Persist state, not inference',
				paragraphs: [
					'Useful continuity includes decisions, pitfalls, project knowledge, unresolved bearings, previous receipts and the identity of the thread or project that asked for work. None of that requires an inference process to stay warm.',
					'A resident can sleep, wake for a bounded run, restore the relevant context, execute through a coding harness, record what happened, and go quiet again.'
				]
			},
			{
				heading: 'Why this changes the product shape',
				paragraphs: [
					'When persistence is outside the model session, the user can close a terminal without conceptually destroying the agent. Work can arrive later from another surface and still resolve to the same project-aware identity.',
					'That is the core of brnrd’s “resident” model: persistent identity and state around bounded local harness runs, rather than a chatbot tab pretending to be permanent.'
				]
			}
		]
	},
	{
		slug: 'remote-coding-agents',
		title: 'Remote coding agents without moving your repository to a remote runner',
		description:
			'Remote reach and remote execution are separate concerns. A control plane can route intent to an agent that still executes beside the repository, tools and credentials on your own machine.',
		kicker: 'architecture',
		lede: '“Use my coding agent remotely” often gets interpreted as “copy the repository into someone else’s compute.” That is one topology, but it is not the only one. The ingress can be remote while execution remains local.',
		sections: [
			{
				heading: 'Separate ingress from execution',
				paragraphs: [
					'A message, issue or review can arrive through a hosted route. A small local daemon can receive the bounded task, resolve the project, invoke the coding harness beside the real checkout, and send progress or durable results back to the originating thread.',
					'The control plane coordinates identity and routing; it does not need to become the machine doing the coding.'
				]
			},
			{
				heading: 'Why local execution can be attractive',
				paragraphs: [
					'Your machine already has the repository, build cache, credentials, test environment and paid harness subscription. Reusing that environment can reduce setup duplication and keeps the execution boundary legible.',
					'brnrd is designed around this split: hosted reach is optional, while the open-source resident engine and coding harness execute where the developer already works.'
				]
			}
		]
	},
	{
		slug: 'coding-agents-from-telegram',
		title: 'Send coding tasks from Telegram to Claude Code on your own computer',
		description:
			'Send a coding task from Telegram and Claude Code or Codex does it on your own computer, in your own repository. Setup, what you get back, and the other ways to do it.',
		kicker: 'workflow',
		lede: 'To send coding tasks from Telegram to Claude Code or Codex on your own computer, install brnrd on that computer and pair it with Telegram. You write the task from your phone. brnrd runs the coding tool you already pay for in your repository and answers in the same chat with a result you can check, often a pull request.',
		relationship:
			'Your repositories and your coding tool stay on your computer. Keep it awake and online while it works.',
		sections: [
			{
				heading: '1. Set up the computer',
				paragraphs: [
					SHELL_SUMMARY,
					'Install git and sign in to a bundled coding-agent CLI on the computer that will do the work. Then install brnrd in a terminal.',
					INSTALL_LINE,
					'Run brnrd setup and choose your coding tool, then follow the pairing instructions for your messaging route.',
					reachSummary('telegram'),
					'In each project you want it to work on, run brnrd add from the project folder. For pull requests, the checkout needs a GitHub origin, and gh must be signed in with access to push a branch and open a pull request.'
				]
			},
			{
				heading: '2. Send a task from your phone',
				paragraphs: [
					'Write the task the way you would brief a colleague: the repository, the change, the checks to run and what you want back. For example:',
					'“In the api repo, fix the 500 error on /export when the date range is empty. Add a test for it. Run the tests. If they pass, open a pull request and send me the link here.”',
					'brnrd answers in the same chat. If it needs a decision, it asks there and waits for your reply. When the task is done you get the result: a pull request link, a test report or a short answer.'
				]
			},
			{
				heading: '3. When a session dies or the plan runs out',
				paragraphs: [
					'Each task gets its own thread. brnrd writes the decisions, the progress and the next steps of that thread to a record kept as plain markdown in git. When a session ends, crashes or hits a usage limit, the next session starts from that record, not from zero, and you do not have to explain the task again.',
					'If Claude Code or Codex reaches its usage limit, the task waits until the limit resets. brnrd plan-check shows how much of the session and weekly quota is left, and when it resets.'
				]
			},
			{
				heading: 'Other ways to do it',
				paragraphs: [
					'If you only want to steer a Claude Code session that is already open in your terminal, the official options from Anthropic are enough and cost nothing extra. They stop when that session or the computer stops.',
					'Open-source Telegram bots give you one bot per machine or per project, and you run and update them yourself. brnrd fits when you want to send a task, put the phone away, and still get a result back if sessions end on the way.'
				],
				comparison: [
					{
						tool: 'Claude Code Channels (Telegram)',
						url: 'https://code.claude.com/docs/en/channels',
						workflow:
							'Anthropic plugin, in research preview, that lets a running Claude Code session read and answer a Telegram bot you create with BotFather. The bot answers only while that session runs.'
					},
					{
						tool: 'Claude Code Remote Control',
						url: 'https://code.claude.com/docs/en/remote-control',
						workflow:
							'Continue a Claude Code session started in your terminal from the Claude app or claude.ai/code. The code runs on your computer. Not Telegram.'
					},
					{
						tool: 'Claude Telegram Bot Bridge',
						url: 'https://github.com/terranc/claude-telegram-bot-bridge#readme',
						workflow:
							'Open-source Python bot that connects the Claude Code SDK to one project folder, with streaming replies, voice messages and a macOS auto-start. Claude Code only.'
					},
					{
						tool: 'Clautel',
						url: 'https://github.com/AnasNadeem/clautel#readme',
						workflow:
							'npm package that runs one Telegram bot per project on your machine over long polling, and can resume a session in the CLI. Claude Code only; sells a license.'
					},
					{
						tool: 'brnrd',
						url: 'https://github.com/hugimuni-labs/brnrd#readme',
						workflow:
							'Runs Claude Code or Codex on your computer, keeps a thread per task across sessions in git, and answers in Telegram with a result you can check, such as a pull request.'
					}
				]
			}
		]
	},
	{
		slug: 'agent-orchestration',
		title: 'How to manage multiple coding agents locally',
		description:
			'Manage multiple coding agents locally with Git worktrees, or use brnrd to carry Claude Code and Codex jobs across sessions and return pull requests.',
		kicker: 'workflow',
		lede: 'To manage multiple coding agents locally, give each independent task its own Git worktree and run its agent session there. A session manager lets you switch between those jobs and review their diffs. For work you want to hand off across sessions, brnrd is a resident on your machine that keeps track of each job and can return a pull request. You can steer it from your phone through Telegram or brnrd.dev.',
		relationship:
			'For pull requests, give brnrd access to the project and permission to push a branch and open a PR on GitHub. Keep the machine awake and online while it works.',
		sections: [
			{
				heading: 'Run independent tasks side by side',
				paragraphs: [
					SHELL_SUMMARY,
					'Start from the same base branch and give each task a worktree with its own branch. For example, have one agent fix a dashboard bug and another update CLI help. Scope each task, run the relevant checks in its worktree, and review the diffs before merging. Worktrees keep edits apart while agents run.',
					'Changes that touch the same code can still conflict at merge time. If one task needs an API change from another, merge the prerequisite first or agree on the interface before starting both.'
				]
			},
			{
				heading: 'Compare tools for managing coding agents',
				paragraphs: [
					'For independent jobs you plan to supervise yourself, choose how you want to open sessions and review changes, such as a terminal UI or a desktop workspace.',
					'For a job you want to leave running while away from your desk, check how the tool preserves the task and where it sends questions and results.'
				],
				comparison: [
					{
						tool: 'Crew',
						url: 'https://getcrew.sh/guides/commands/',
						workflow: 'Groups Git worktrees into workspaces and launches Claude Code in them.'
					},
					{
						tool: 'cctakt',
						url: 'https://github.com/taiki3/cctakt#readme',
						workflow:
							'Terminal UI that dispatches Claude Code workers into separate worktrees and shows changes for review.'
					},
					{
						tool: 'Tumux (formerly tumuxi)',
						url: 'https://github.com/tlepoid/tumux#readme',
						workflow: 'Terminal UI for running coding agent sessions in parallel.'
					},
					{
						tool: 'Workbench',
						url: 'https://github.com/nswai983/workbench#readme',
						workflow: 'CLI that runs background coding tasks, one agent per worktree.'
					},
					{
						tool: 'Parallel Code',
						url: 'https://parallelcode.app/',
						workflow:
							'Desktop workspace for running agents side by side with a worktree per task and diff review.'
					},
					{
						tool: 'Claude Squad',
						url: 'https://github.com/smtg-ai/claude-squad#readme',
						workflow:
							'Terminal manager for coding agents such as Claude Code and Codex, with tmux sessions and separate Git worktrees.'
					},
					{
						tool: 'Nimbalyst',
						url: 'https://www.nimbalyst.com/docs/developer-features/worktrees/',
						workflow:
							'Runs agent sessions on separate branches with a worktree and reviewable diff for each.'
					},
					{
						tool: 'Conductor',
						url: 'https://www.conductor.build/docs/concepts/parallel-agents',
						workflow:
							'Runs parallel agents in separate workspaces, each with its own branch and worktree.'
					},
					{
						tool: 'Polyscope',
						url: 'https://getpolyscope.com/',
						workflow:
							'Runs a team of agents in parallel on a Mac and can start multiple agents from one prompt.'
					},
					{
						tool: 'Warp',
						url: 'https://docs.warp.dev/guides/agent-workflows/how-to-run-multiple-ai-coding-agents/',
						workflow: 'Documents running parallel agents in dedicated Git worktrees.'
					},
					{
						tool: 'JetBrains Air',
						url: 'https://www.jetbrains.com/help/air/air-in-ides-start-a-session.html',
						workflow:
							'Offers a local worktree mode for running parallel agent tasks in separate checkouts.'
					},
					{
						tool: 'brnrd',
						url: 'https://github.com/hugimuni-labs/brnrd#readme',
						workflow:
							'Keeps a thread per job across local CLI sessions, takes steering from phone or Telegram, and can send back a PR.'
					}
				]
			},
			{
				heading: 'Hand off work that spans sessions',
				paragraphs: [
					'With brnrd set up on a Mac or Linux machine, send a separate job for each outcome. For example, ask it to fix a dashboard bug, run the dashboard tests, and send back a PR. In another thread, ask it to update the CLI help and report the checks it ran. Name the repository in each request.',
					'brnrd runs the configured coding CLI on your machine. It records decisions, progress and remaining work in the thread so a later session can pick up the same job. If it asks for a decision, reply in the thread from your phone. When a job returns a PR, review the diff and checks before merging.'
				]
			}
		]
	}
];

export function searchTopicBySlug(slug: string): SearchTopic | undefined {
	return SEARCH_TOPICS.find((topic) => topic.slug === slug);
}
