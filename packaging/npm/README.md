# brnrd

brnrd runs <span data-support="shells/labels">Claude Code, Codex, Grok Build, or Mistral Vibe</span> on your Mac or Linux machine using the coding subscription you already
have. Hand it a job from a connected phone or chat, then return to the thread for its result. This npm
package installs the brnrd launcher and pins the initial checkout to the package release.

<!-- support:fence/6 -->
```bash
npm install -g brnrd
brnrd setup
```
<!-- /support -->

This package is a launcher for brnrd's one install: a git checkout of brnrd at `~/.brnrd/src` that your
resident can change, with a stable command at `~/.brnrd/bin/brnrd`. The first run executes the installer
shipped inside this package (the same `install.sh` as <span data-support="command/main"><code>curl -fsSL https://brnrd.dev/install | sh</code></span>),
pinned to this package's release: it clones the tag `v<version>` on a branch `stable` and sets
`git config brnrd.update stable`. Every run after that hands the call to `~/.brnrd/bin/brnrd`.

<span data-support="command/npx-command"><code>npx brnrd &lt;command&gt;</code></span> makes the same install. npx puts no `brnrd` on your PATH; the installer prints the
line that adds `~/.brnrd/bin`.

**Updating** is the loom's job, not npm's. With `update = stable` it offers each new release once its
checks are green, and `brnrd runtime update take` (or the resident) merges it into the checkout, alongside any changes of your own.
<span data-support="command/npm-update"><code>npm update -g brnrd</code></span> changes only this launcher.

Requirements: macOS or Linux (on Windows, inside WSL), git, and `uv`. When uv is missing, the installer
downloads uv's official installer to a temporary file and runs it. Nothing is piped from the network into
a shell.

Upgrading from a launcher up to 0.7.x: those installed brnrd from PyPI into
`~/.local/share/brnrd/venv`. That venv is left in place and no longer used; the launcher says so once.

Source and docs: https://github.com/hugimuni-labs/brnrd
