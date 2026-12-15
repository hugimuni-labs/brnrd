# brnrd

brnrd runs your chosen coding-agent CLI on your Mac or Linux machine using the coding subscription you already
have. Hand it a job from a connected phone or chat, then return to the thread for its result. This npm
package installs the brnrd launcher and pins the initial checkout to the package release.

<!-- support:shells -->
Bundled coding-agent shells: Claude Code (`claude`), Codex (`codex`), Grok Build (`grok`), Mistral Vibe (`vibe`). Sign in to at least one on the machine that runs brnrd.
<!-- /support -->

<!-- support:install/npm -->
```bash
npm install -g brnrd
```
<!-- /support -->

```bash
brnrd setup
```

This package is a launcher for brnrd's one install: a git checkout of brnrd at `~/.brnrd/src` that your
resident can change, with a stable command at `~/.brnrd/bin/brnrd`. The first run executes the installer
shipped inside this package, the same installer served by brnrd.dev,
pinned to this package's release: it clones the tag `v<version>` on a branch `stable` and sets
`git config brnrd.update stable`. Every run after that hands the call to `~/.brnrd/bin/brnrd`.

The one-off launcher makes the same install (append the command and its arguments):

<!-- support:install/npx -->
```bash
npx brnrd
```
<!-- /support -->

npx puts no `brnrd` on your PATH; the installer prints the
line that adds `~/.brnrd/bin`.

**Updating** is the loom's job, not npm's. With `update = stable` it offers each new release once its
checks are green, and `brnrd runtime update take` (or the resident) merges it into the checkout, alongside any changes of your own.
This changes only the launcher:

<!-- support:install/npm-update -->
```bash
npm update -g brnrd
```
<!-- /support -->

Requirements: macOS or Linux (on Windows, inside WSL), git, and `uv`. When uv is missing, the installer
downloads uv's official installer to a temporary file and runs it. Nothing is piped from the network into
a shell.

Upgrading from a launcher up to 0.7.x: those installed brnrd from PyPI into
`~/.local/share/brnrd/venv`. That venv is left in place and no longer used; the launcher says so once.

Source and docs: https://github.com/hugimuni-labs/brnrd
