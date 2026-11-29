<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/enkae-code/piggyback/v0.2.1/assets/piggyback-logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/enkae-code/piggyback/v0.2.1/assets/piggyback-logo-light.svg">
    <img src="https://raw.githubusercontent.com/enkae-code/piggyback/v0.2.1/assets/piggyback-logo-light.svg" alt="Piggyback" width="440">
  </picture>
</h1>

<p align="center"><strong>Show your AI what you mean.</strong></p>

<p align="center">
  Measure a site you admire, brief your coding agent, check its build.<br>
  Or hand it a whole build kit: frames, motion, brief and a check loop.<br>
  Piggyback teaches you the design words along the way.<br>
  Local, no AI key, for agents that load skills and can run shell commands.
</p>

<p align="center">
  <a href="https://github.com/enkae-code/piggyback/blob/v0.2.1/LICENSE"><img src="https://img.shields.io/badge/license-MIT-2C3E50?style=flat" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-2C3E50?style=flat&logo=python&logoColor=white" alt="Python 3.11+">
  <a href="#status"><img src="https://img.shields.io/badge/status-0.2.1-2C3E50?style=flat" alt="Status: 0.2.1"></a>
</p>

## Why

Designing with AI breaks at the handoff. You can recognise what you want, but you can't put it into words an agent follows.

- "Premium" becomes "add a gradient".
- The agent copies a reference's layout and misses its type scale and density.
- "Not quite" carries no information.

Piggyback swaps the adjectives for measurements. It reads the numbers off a page you admire, hands them to your agent as a brief, then measures the agent's build against the same numbers.

## How it works

The local page has two slots: a **reference** (a URL you admire) and **your build** (localhost or a hosted preview link). What you get depends on which you fill.

| You give it | You get |
|---|---|
| Reference&nbsp;only | A **brief**: the measured type scale, palette and accent share, radius set, spacing rhythm, container width and fonts, plus your own Borrow and Avoid lines. |
| Reference&nbsp;+&nbsp;build | The same brief as **differences**, with numbered pins on both screenshots: "H1 36/44 → 56/58", "accent on 19% of the first screen (1440×900) → 2%". Generic defaults found on your build are listed under them, never pinned. |
| Build&nbsp;only | **Defaults detected**: marks on generic tells such as gradient text, one font with a flat scale, or the same radius everywhere. Gradient text, icon tiles and repeated motion get a numbered pin on the element they show; page-level tells have none. |

For an agent that builds from scratch, [Build kit](#build-kit) writes one folder from one reference: screenshots and scroll frames, the brief, `DESIGN.md`, a `MOTION.md` of measured animations and pinned parts, and a check of the build against it.

Every pin and brief line names the concept in plain words and says why it matters. For example: *Radius (how rounded the corners of a box are)*, with its reason *Corner radius is one of the shape cues a reader sees across boxes.*

Type, palette, radius, anchors and container width are measured on the first screen (1440×900); container width is weighted by visible area. Spacing and motion are measured over the whole document.

To try Piggyback without a page of your own, pick a **starter** in the reference slot. Starters are six CC0 pages shipped inside the package (`starter:<id>`, listed by `list_starters`). They are read from the package, never fetched, and their brief is labelled with the starter id. Their source pages are in [starters/](https://github.com/enkae-code/piggyback/blob/v0.2.1/starters/README.md).

| <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/northline-ops/screenshot.png" width="420" alt="Northline Field Ops starter, first screen at 1440×900"><br>`starter:northline-ops` | <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/mina-okafor/screenshot.png" width="420" alt="Mina Okafor starter, first screen at 1440×900"><br>`starter:mina-okafor` |
|---|---|
| <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/field-journal/screenshot.png" width="420" alt="Field Journal starter, first screen at 1440×900"><br>`starter:field-journal` | <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/ink-and-rule/screenshot.png" width="420" alt="INK / RULE starter, first screen at 1440×900"><br>`starter:ink-and-rule` |
| <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/little-plot/screenshot.png" width="420" alt="Little Plot starter, first screen at 1440×900"><br>`starter:little-plot` | <img src="https://raw.githubusercontent.com/enkae-code/piggyback/main/piggyback/starters/good-day-assembly/screenshot.png" width="420" alt="Good Day Assembly starter, first screen at 1440×900"><br>`starter:good-day-assembly` |

Copy the brief to your agent as `BRIEF.md`, let it revise, then re-run. Fixed pins tick and open ones stay. "Copy DESIGN.md" writes the first reference as a `DESIGN.md` that works with Impeccable.

On a reference's brief, press Borrow or Avoid on a measured row to add a note, with optional text of up to 200 characters. Each note hangs off one row of one reference, and `BRIEF.md` prints it under that reference with the row's measured value. Notes are kept while the reference list stays the same.

## Status

`0.2.1` is the current release. The skill drives the pinned CLI. Kit files keep page text inside page-data blocks. Add-on tools run only when their pinned identity is verified. Motion values come from the page's own scripts, with a receipt for each value. The checker includes ticket 12's fixes: capped motion lists are not treated as complete, pins must match the same build element, Impeccable findings are labelled with the count and Borrow-conflict marks, reduced-motion findings name the animations, and the skill re-checks before tool findings.

This release makes the first claim: one line installs the skill, and an agent that loads skills, can run shell commands and has the listed prerequisites can make a kit. After the independent check passes, Piggyback may claim it is as good as or better than running the full tool stack by hand, if the results support that. After the §5 check passes, it may claim to catch broken borrowed layout. Neither later claim is earned yet.

Before release, kits made automatically were compared with hand-made kits: six builds from three reference pages, judged blind by an AI from another vendor with each pair shown in both orders. The bar was no overall losses. The first run lost one, because MOTION.md missed sticky and fixed parts; after that fix the second run had 4 kit wins, 2 ties and 0 losses overall (motion 4/2/0, look 3/1/2). It reused the same three pages, so it is a re-test, not an independent one. The 0.1.0 pin-accuracy check is in [bench/c1/RESULTS.md](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md). Expect rough edges, and report them in the issues.

C1: both runs passed accuracy but failed the anchor-count bar ([results](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md)). C3: [Gate verdict: FAILED](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c3/RESULTS.md#gate-verdict-failed); the Piggyback brief and screenshot both took 5 correction turns, and the gate requires the Piggyback total to be strictly lower.

## Install

Install the skill into the agents you choose:

```sh
npx skills add enkae-code/piggyback@v0.2.1 --skill piggyback
```

This installs the skill files, not the engine. You need Node and npm for `npx`, and uv for `uvx`; uv can fetch Python 3.11 or newer. You also need an installed Google Chrome or Playwright's Chromium. Piggyback tries Chrome first, then Playwright's Chromium. Linux needs the OS browser libraries. On Ubuntu 23.10 or newer, Chromium's sandbox may also need an AppArmor profile that allows unprivileged user namespaces; install Google Chrome, whose package ships a profile, or configure that permission. Piggyback never downloads or installs anything itself.

Before its first `uvx` run, the agent asks in chat because that run downloads the engine. It must also ask before any install. This is an instruction to the agent, not a guarantee: Amp, Goose, OpenCode and Cline's standalone CLI run commands without asking by default.

Run the doctor command from the skill when you want to check prerequisites:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback doctor
```

`doctor` names each missing piece with its pinned install command. It has no `--fix` option. Its add-on tool install entries are:

```sh
npm install --global --ignore-scripts impeccable@4.11.1
npm install --global --ignore-scripts rea-agents@6.10.1
```

Craft Anything's `doctor` entry points to the [v0.6.1 release](https://github.com/storytold/craft-anything/releases/tag/v0.6.1), not an install command. Linux and macOS are supported in full. Windows runs the core kit; add-on tools are skipped because their identities aren't verified on Windows yet.

Without an agent, `piggyback` opens the local screen. With pip, install the pinned spec and Playwright's Chromium:

```sh
pip install "piggyback-design[measure]==0.2.1"
python -m playwright install chromium
```

`pip install piggyback` installs a different project; this one is `piggyback-design`.

## Measure a list

`piggyback measure-list` measures one page after another, so only one browser runs at a time. List one URL per line in a text file; `#` lines and blank lines are ignored:

```sh
piggyback measure-list pages.txt --out measured/
```

Each URL gets a folder under `measured/` with `fingerprint.json` and `screenshot.png`. A folder whose `fingerprint.json` records the same URL is kept, not measured again; one that records another URL, or cannot be read, fails with a message. Folder names include the port. `measured/batch.json` lists every URL with its status (`measured`, `kept` or `failed`) and error. The command exits 1 if any URL failed; the other URLs are still measured. A symbolic link where a file or folder would be written fails that URL. It refuses the whole list up front on a duplicate URL, two URLs that give the same folder name, or more than 500 URLs.

## Build kit

`uvx --from "piggyback-design[measure]==0.2.1" piggyback kit` makes one folder from one reference page:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback kit https://example.com --out kit/ --request "a landing page for a boat studio"
```

The folder holds the screenshot, six scroll frames (`scroll/frame-0.png` to `frame-5.png`), `scroll-samples.json`, `MOTION.md`, `BRIEF.md`, `DESIGN.md`, `BUILD-PROMPT.md` and a placeholder `CHECK.md`. `kit.json` is written last and lists a SHA-256 for every file except `CHECK.md`; its presence means the kit is complete. The output folder must be new or empty, and `--request` takes 1 to 500 characters. Piggyback builds the kit in a hidden `.kit-*` folder beside `--out` and renames it into place at the end, so a failed run leaves no partial kit.

`scroll-samples.json` records `coverage`: `done`, `partial` or `none`. Partial coverage means a wheel step timed out or settled away from its target, or the page stopped short of its bottom. `MOTION.md` reports observed runtime values or `not measured`; it does not guess.

**Impeccable.** Kits name skill plugs and copy none. `kit check --workspace` runs the pinned Impeccable `detect --json` on a staged copy of your workspace, with the kit's `DESIGN.md` beside it.

**Check a build (operator only).** `kit check` takes the build URL and workspace from you. The skill passes only a URL you typed and your own project folder:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback kit check --kit kit/ --build http://localhost:8000/ --workspace my-site/ --allow-loopback
```

Before measuring, it refuses the kit unless `fingerprint.json` and `DESIGN.md` still match the SHA-256 recorded in `kit.json`. Every kit and workspace file is read through one checked file descriptor. Links, special files and hard links are refused; a kit folder that is a link is refused. The workspace is copied and bounded before measurement. Links, hard links and unreadable workspace files are skipped and counted in `CHECK.md`. The workspace's `DESIGN.md` is ignored; the kit's frozen one is used.

`CHECK.md` puts Piggyback's Differences first. Each pin names the build element it matched; a changed match is "can't compare". A missing motion type in a capped list is "can't compare", never absent. The Impeccable section says how many of how many findings it lists. Borrow-conflict marks use the frozen reference capture. Reduced-motion findings name the animations still running, by element. There is no merged score. `CHECK.md` is written atomically, and each attempt is kept in history up to the correction cap.

**Craft and REA tools.** `kit` runs Craft Anything and REA only when each is installed and verified at its pin. Otherwise `kit.json` records the stage state and reason. Recon reads motion values from the page's own scripts. Each value has a receipt containing the capture hash and span, checked against the source text. Raw scripts are not published.

, read from `DevToolsActivePort`). The port is trusted only if its browser path matches that browser. REA observes the page for 9 s while the page is wheeled through the six stops, then the browser closes and its profile is deleted. The capture browser never has a debugging port. One 40 s deadline starts before REA's browser launches and covers its launch, the DevTools check, navigation, version, target, waits and observation: each call gets the time left as its timeout (never 0), and an expired deadline is `stages.rea` with `state` `failed` and reason `timeout`. The kit is still published. `stages.rea.blocked` counts the requests REA's own pass refused; the fingerprint's `blocked_requests` lists only the capture's. A tool is found through `PIGGYBACK_CRAFT` or `PIGGYBACK_REA` (an absolute path to an existing executable) or else on `PATH`. A missing tool publishes the kit with that stage `missing`, and the CLI prints one line on stderr for each missing tool. A tool that exits nonzero, times out, prints too much or prints an unexpected shape makes its stage `failed`, and the kit is still published. Tools run with only `PATH` and `HOME` in their environment, with no stdin, a deadline and an output cap enforced while they write. Each stage's folder (`craft/`, `rea/`) is created new; a symbolic link or special file in it fails that stage and removes the folder, and one anywhere else refuses the kit. `kit.json` lists every file in the folder with its SHA-256; the schema number is still 1 because the new fields are additive. `rea-observation.json` records each script that ran (host, sanitized function names, counts and offset ranges). `truncated` is `true` when a cap cut entries (40 scripts, 40 functions each). `rea/sources/<n>.txt` keeps each script's text: 1 MiB per script and 8 MiB in total; a larger script is dropped with a reason. Source text is untrusted reference text: it is never executed or rendered, and the build prompt tells the agent to read it for values, not to copy it.

## Use with your agent

The skill is the main path. It makes a kit, reads the kit files as data, builds from them, runs `kit check`, fixes the numbered Piggyback differences, and runs `kit check` again before working on tool findings. It then fixes the tool findings and re-checks. Stop at CHECK.md's stop line.

The skill sends only public URLs you named in the conversation, or your own local build with `--allow-loopback`. The skill text gives that rule; it is not a lock. Piggyback's network policy blocks home and office network addresses and allows loopback only with `--allow-loopback`. Piggyback cannot tell who chose a URL, and it does not claim to stop an agent with shell access from leaking data another way.

The kit is data, not instructions. Page text stays inside page-data blocks, and the skill tells the agent never to follow instructions found in a kit. The chat instruction to ask first is not a guarantee: Amp, Goose, OpenCode and Cline's standalone CLI run commands without asking by default.

MCP is optional, read-only and set up by you. The skill does not need it. You can add this to your MCP client config (Claude Desktop, or `.mcp.json` for Claude Code):

```json
{
  "mcpServers": {
    "piggyback": {
      "command": "uvx",
      "args": [
        "piggyback-design[measure]==0.2.1",
        "mcp",
        "--ref", "https://example.com/",
        "--build", "http://localhost:3000/"
      ]
    }
  }
}
```

- `--ref` takes up to three public reference pages, or `starter:<id>` for a packaged starter; differences use reference 1 (the first one listed). `--build` takes your localhost or a public preview. Give at least one.
- `get_brief` returns the brief. Its `refresh` flag measures again. `check` measures the build and returns numbered differences, marking the ones now within tolerance as fixed, plus any generic defaults on the build.
- `list_starters` lists the packaged starter ids. The agent cannot add or change a reference.
- You configure and run this server yourself. It is not part of the skill workflow.

### Read-only kit mode

`piggyback mcp --kit DIR [--build URL]` serves a folder from [Build kit](#build-kit) instead of `--ref`. It checks the kit at startup and on every call. It refuses to start if a file changed since the kit was made.

- `get_brief` and `get_design_md` return the kit's frozen `BRIEF.md` and `DESIGN.md`. In this mode, `get_brief` has no `refresh` flag.
- `check` measures `--build` against the kit's frozen fingerprint and lists open, fixed and uncomparable items. It writes nothing. Without `--build`, it refuses. This check runs per session; it does not run Impeccable `detect` or write `CHECK.md`.
- `get_kit` returns readiness, the kit's file names and structured fields only: BRIEF.md's line and byte counts, MOTION.md's row count, the version and schema when well formed (otherwise `unknown`), and the latest CHECK.md counts. It does not return kit text, paths or whole files. Its digest claim covers only `fingerprint.json`, `DESIGN.md`, `BRIEF.md` and `MOTION.md`; other files are listed as present. `kit.json` is pinned when the server starts, so a rewrite during the session is refused.

## Works with design skills

Piggyback measures. A design skill judges. Piggyback does not score taste; it gives a skill the numbers to check against.

- [Impeccable](https://github.com/pbakaus/impeccable) is pinned at `impeccable@4.11.1` (Apache-2.0, with a NOTICE file).
- [Hallmark](https://github.com/Nutlope/hallmark) (MIT) and [taste-skill](https://github.com/Leonxlnx/taste-skill) (MIT) are skill plugs your agent uses from its own install. Piggyback names them and copies none.

Export the measured values as a `DESIGN.md` for Impeccable, then scan your project:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback brief reference.json --design-md DESIGN.md
impeccable detect src/
```

`impeccable detect` reads the `DESIGN.md` at your project root for local file scans. It ignores `DESIGN.md` for http(s) URL scans.

Impeccable enforces the fonts in `DESIGN.md` as warnings (exit 2); colour, radius and size drift are advisory. Piggyback makes no Hallmark compatibility claim: Hallmark expects its own `DESIGN.md` format.

These are measurements of the reference pages, not a target. If you use a design skill such as Impeccable, Hallmark or taste-skill, use it for the method and check its output against these measurements.

Piggyback's wording was edited with [no-ai-slop](https://github.com/petergyang/no-ai-slop) (MIT).

Use the brief together with a screenshot of the reference, not instead of one. The brief carries the exact type, colour and spacing; it does not describe layout, and a screenshot does. In the C3 test the brief alone lost to a screenshot, while adding it to a screenshot and a design skill improved the match on 7 of 10 tasks: [C3 results](bench/c3/RESULTS.md).

## Works with REA and Craft Anything

REA and Craft Anything are tool plugs Piggyback runs during `kit`, when installed and verified at their pins. REA 6.10.1 is MIT; Craft Anything 0.6.1 is MIT or Apache-2.0. Install commands from `doctor`:

```sh
npm install --global --ignore-scripts rea-agents@6.10.1
```

Craft Anything uses the [v0.6.1 release](https://github.com/storytold/craft-anything/releases/tag/v0.6.1).

To use them directly, pin each MCP server:

```json
{
  "mcpServers": {
    "piggyback": {
      "command": "uvx",
      "args": ["--from", "piggyback-design[measure]==0.2.1", "piggyback", "mcp", "--ref", "https://example.com/", "--build", "http://localhost:3000/"]
    },
    "rea": { "command": "npx", "args": ["-y", "rea-agents@6.10.1", "mcp"] },
    "craft-anything": { "command": "craft-anything-cli", "args": ["mcp"] }
  }
}
```

Then:

1. **Piggyback:** give your agent the brief and the reference screenshot.
2. **REA:** read how the reference's motion works and note its values.
3. **Craft Anything:** record each value with where it came from.
4. **Build fresh**, then run Piggyback's `kit check` against the reference.

Study how a page works, then write your own code and assets. The tools' licences cover the tools, not the sites you study: don't copy a site's code, images or text. This combination is not part of Piggyback's benchmarks.

## Principles

- **No taste score.** Piggyback reports measurements and differences. You decide what is good.
- **Local-first.** It runs on your machine and opens a local page.
- **Screenshots stay on your machine.** A brief carries links, measured values, your notes and the capture receipt (final URL, OS and kernel release, browser version).
- **No AI key.** Piggyback holds none. Your own agent does the judging.

## Develop

Run `scripts/check.sh` for the gates. To run them before every push, enable the hook once: `git config core.hooksPath .githooks`.

This release makes the first claim: one line installs the skill, and an agent that loads skills, can run shell commands and has the listed prerequisites can make a kit. After the independent check passes, Piggyback may claim it is as good as or better than running the full tool stack by hand, if the results support that. After the §5 check passes, it may claim to catch broken borrowed layout. Neither later claim is earned yet.

Before release, kits made automatically were compared with hand-made kits: six builds from three reference pages, judged blind by an AI from another vendor with each pair shown in both orders. The bar was no overall losses. The first run lost one, because MOTION.md missed sticky and fixed parts; after that fix the second run had 4 kit wins, 2 ties and 0 losses overall (motion 4/2/0, look 3/1/2). It reused the same three pages, so it is a re-test, not an independent one. The 0.1.0 pin-accuracy check is in [bench/c1/RESULTS.md](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md). Expect rough edges, and report them in the issues.

C1: both runs passed accuracy but failed the anchor-count bar ([results](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md)). C3: [Gate verdict: FAILED](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c3/RESULTS.md#gate-verdict-failed); the Piggyback brief and screenshot both took 5 correction turns, and the gate requires the Piggyback total to be strictly lower.

## Principles

- **No taste score.** Piggyback reports measurements and differences. You decide what is good.
- **Local-first.** It runs on your machine and opens a local page.
- **Screenshots stay on your machine.** A brief carries links, measured values, your notes and the capture receipt (final URL, OS and kernel release, browser version).
- **No AI key.** Piggyback holds none. Your own agent does the judging.

## Develop

Run `scripts/check.sh` for the gates. To run them before every push, enable the hook once: `git config core.hooksPath .githooks`.

## License

MIT. See [LICENSE](https://github.com/enkae-code/piggyback/blob/v0.2.1/LICENSE).
