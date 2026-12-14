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

`0.2.1` is the current release. The skill drives the pinned CLI. The kit's Markdown files keep page text inside page-data blocks. Add-on tools run only when their entry file (the binary or launcher script) matched its pinned SHA-256 when the stage began; for REA, this check happens before the page capture. Later launches reuse that verified path. Files a tool loads aren't hashed, and changes after the check aren't detected. Runtime motion is measured from the page's scroll samples. Recon separately reads motion values from the page's own scripts, each with a receipt naming its source; it runs only when the pinned REA add-on captures the page, so it doesn't run on Windows yet. The checker includes ticket 12's fixes: capped motion lists are not treated as complete, a pin counts as fixed only while the build element keeps its tag, the first 80 characters of its text and its place in the page, Impeccable findings are labelled with the count and Borrow-conflict marks, reduced-motion findings name the animations, and the skill re-checks before tool findings. When the element's place can't be recorded in full (it sits more than 32 levels deep, or a tag on its path has a name too long or unusual to record), the pin is reported as not comparable, never as fixed.

This release makes the first claim: one line installs the skill, and an agent that loads skills, can run shell commands and has the listed prerequisites can make a kit. After the independent check passes, Piggyback may claim it is as good as or better than running the full tool stack by hand, if the results support that. After the §5 check passes, it may claim to catch broken borrowed layout. Neither later claim is earned yet.

Before release, kits made automatically were compared with hand-made kits: six builds from three reference pages, judged blind by an AI from another vendor with each pair shown in both orders. The bar was no overall losses. The first run lost one, because MOTION.md missed sticky and fixed parts; after that fix the second run had 4 kit wins, 2 ties and 0 losses overall (motion 4/2/0, look 3/1/2). It reused the same three pages, so it is a re-test, not an independent one. The 0.1.0 pin-accuracy check is in [bench/c1/RESULTS.md](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md). Expect rough edges, and report them in the issues.

C1: both runs passed accuracy but failed the anchor-count bar ([results](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c1/RESULTS.md)). C3: [Gate verdict: FAILED](https://github.com/enkae-code/piggyback/blob/v0.2.1/bench/c3/RESULTS.md#gate-verdict-failed); the Piggyback brief and screenshot both took 5 correction turns, and the gate requires the Piggyback total to be strictly lower.

## Install

Install the skill into the agents you choose:

```sh
npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback
```

This installs the skill files, not the engine. The skills CLI clones the tagged repository, so it needs Git on `PATH`. You need Node.js 22.20 or newer and npm for `npx`, and uv for `uvx`; uv can fetch Python 3.11 or newer. You also need an installed Google Chrome or Playwright's Chromium. Piggyback tries Chrome first, then Playwright's Chromium. Linux needs the OS browser libraries. On Ubuntu 23.10 or newer, Chromium's sandbox may also need an AppArmor profile that allows unprivileged user namespaces; install Google Chrome, whose package ships a profile, or configure that permission. Piggyback never downloads or installs anything itself.

Before its first `uvx` run, the agent asks in chat because that run downloads the engine. It must also ask before any install. This is an instruction to the agent, not a guarantee: Amp, Goose, OpenCode and Cline's standalone CLI run commands without asking by default.

Run the doctor command from the skill when you want to check prerequisites:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback doctor
```

`doctor` names each missing piece with its pinned install command where that add-on has a pinned build for your platform. It has no `--fix` option. On Linux x64 and macOS, its add-on tool install entries are:

```sh
npm install --global --ignore-scripts impeccable@4.11.1
npm install --global --ignore-scripts rea-agents@6.10.1
```

rea-agents@6.10.1 needs a newer Node.js: 22.23.4 or newer on 22, 24.22.1 or newer on 24, or 26.12.1 or newer.

Craft Anything's `doctor` entry points to the [v0.6.1 release](https://github.com/storytold/craft-anything/releases/tag/v0.6.1), not an install command, on Linux x64 and macOS. Linux arm64 also has a pinned Impeccable and REA build, but no Craft build; its Craft stage is `skipped`.

Where an add-on has no pinned build, `doctor` says it isn't supported here and gives no install command or release link. This applies to all three add-ons on Windows, and to Craft on Linux arm64. The core kit runs without these add-ons.

On Ubuntu 26.04, AppArmor lets Playwright's bundled browser use its sandbox only from its default folder, `~/.cache/ms-playwright` under `/home`: with `PLAYWRIGHT_BROWSERS_PATH` set elsewhere, or a home folder outside `/home`, it stops with "No usable sandbox". An installed Google Chrome is used first and isn't affected.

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

`piggyback kit` makes one folder from one reference page, for an agent to build from:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback kit https://example.com --out kit/ --request "a landing page for a boat studio"
```

The folder holds the screenshot, six scroll frames (`scroll/frame-0.png` to `frame-5.png`), `scroll-samples.json` (measured scroll and motion values), `MOTION.md` (the same motion as one table: each value is `observed/runtime` or `not measured`, never guessed; fixed elements that held their place while scrolling, and sticky elements stuck at their top at a sampled scroll position, are listed first as pins), `BRIEF.md`, `DESIGN.md` (the measured tokens, then a short motion summary whose row IDs match `MOTION.md`), `BUILD-PROMPT.md` and `CHECK.md` (a placeholder until you run `kit check`). `kit.json` is written last and lists a SHA-256 for every file except `CHECK.md`, which `kit check` rewrites; its presence means the kit is complete. The folder must be new or empty, and `--request` takes 1 to 500 characters. The kit is built in a hidden `.kit-*` folder beside `--out` and renamed into place at the end, so a failed run leaves no partial kit. On Linux and macOS, the folder is created owner-only (0700) and moved into place, so the published kit folder is owner-only too. On Windows, Python 3.12.4 and later (3.11.10 and later in the 3.11 series) limit it to your account, administrators and the system account; earlier versions give it the access of the folder it's made in, so make kits inside a folder only you can open.

The browser worker of a kit run has a 240 s time limit. REA then runs in its own worker with 45 s: its 40 s stage plus 5 s of start-up. On Linux and macOS, a worker that runs out of time gets 5 s to clean up before it is killed. A plain measure has 90 s. The arrival screenshot can delay the +200 ms sample; `actual_ms` shows by how much; it is not an end-to-end deadline, because the build stages run after it.

`scroll-samples.json` records `coverage`: `done`, `partial` or `none` (the page did not scroll). `partial` means a wheel step timed out or settled away from its target, or the page stopped short of its bottom (`scrollable_end_px`, read after the last step). `scroll_onset_ms` is the time until `scrollY` first changes after a wheel step. In `dense`, `actual_ms` is when Python requested the sample (Python's monotonic clock), not the browser's paint time.

**Impeccable.** Kits name skill plugs and copy none. The tool is found through `PIGGYBACK_IMPECCABLE` or `PATH`, and its version is recorded in `kit.json`. A missing tool is a `missing` stage and the kit is still published. An unverified tool is skipped. `kit check --workspace` runs the platform engine it verified, not the npm launcher.

**Check a build.** After your agent has built from the kit, you or your agent measure the build against the kit's frozen `fingerprint.json`, with a build URL and project folder you gave:

```sh
uvx --from "piggyback-design[measure]==0.2.1" piggyback kit check --kit kit/ --build http://localhost:8000/ --workspace my-site/ --allow-loopback
```

The skill passes only a URL you typed and your own project folder. Before measuring, `kit check` refuses the kit unless `fingerprint.json`, `DESIGN.md`, `BRIEF.md` and `MOTION.md` still match the SHA-256 that `kit.json` recorded when the kit was made. Every kit file and workspace file Piggyback reads goes through one checked file descriptor: a file that is a link, a special file (a FIFO would block) or a hard link is refused, and a kit folder that is a link is refused. These checks cover the file being opened, not the folders on the way to it, so no other program should change the kit or workspace folders while a command runs. The workspace is copied and bounded before the build is measured: 50 MB read in total, 5000 files and folders, 32 levels deep. Past a bound Impeccable is `skipped: workspace too large` and the gap check still runs. Links, hard links and unreadable files in the workspace are skipped and counted in CHECK.md. A workspace `DESIGN.md` is ignored: the kit's frozen one is used. With `--allow-loopback`, the loopback exception covers only the build's own address and port: a local build can't reach a second local port (an API on `:8080`, for example) during measurement, and its public requests follow the normal network policy.

The check measures the build at the kit's viewport and lists the differences the same way the brief does. Each attempt lists what is fixed, what is still open and what is uncomparable (a reference item the build does not report, such as a navigation with no measured line-height). "No actionable gaps remain" needs both lists empty.

Impeccable runs `impeccable detect --json` on the copy of your `--workspace`, with the kit's `DESIGN.md` beside it; its paths and text have absolute paths removed. Impeccable is never given a URL to open: it gets files, and those files can contain URLs as text (DESIGN.md names the reference).

`CHECK.md` puts Piggyback's Differences first. Anchor pins name the matched build element. Page-level and aggregate motion pins report measured differences. When the anchor moves, the line reads: `<label>: can't compare this round. The check matched a different build element than last time; the next check compares again.` A missing motion type in a capped list is "can't compare", never absent. The Impeccable section says how many of how many findings it lists. Borrow-conflict marks use the frozen reference capture. Reduced-motion findings name the animations still running, by element. There is no merged score.

`CHECK.md` is the one file a check rewrites: it is written atomically, and the kit's `kit.json` digests leave it out. Each run appends an attempt. Earlier attempts keep one summary line; the newest has its full text. A new `--build` URL starts a new history, and after 3 attempts the check stops and says so. A `CHECK.md` it cannot read starts attempt 1 with a note. The frozen reference is never refreshed. A kit's files live in the folder the agent writes, so the digest check cannot stop an agent that rewrites `kit.json` and the reference together. This is a comparison of measurements, not a taste score.

**Craft and REA tools.** `piggyback kit` runs each tool only when it is installed and its entry file matched its pin at the start of the stage. Craft Anything (`craft-anything-cli`) works from the captured frames. It compares each scroll stop's arrival frame (`scroll/frame-k-arrival.png`, taken right after the stop's +0 ms sample) with the frame after the dense samples (`scroll/frame-k.png`). All of Craft's calls run in one MCP stdio session per kit, because Craft keeps evidence in the process that wrote it. Craft records which stops change after arriving in a temporary `recon.cany` project. Piggyback publishes the pixel differences in `craft/HANDOFF.md`. This is a pixel comparison, not a motion oracle. Craft's journal records absolute paths, so the temporary project and its journal are discarded before the kit is published. A link or hard link in Craft's temporary tree fails the stage. If the check passes, Piggyback creates `craft/HANDOFF.md` new, mode 0600.

REA (`rea`) runs after the scroll capture, in its own short-lived browser. That browser loads the page again with a debugging port on `127.0.0.1` (the OS picks the port, read from `DevToolsActivePort`). The port is trusted only if its browser path matches that browser. REA observes the page for 9 s while the page is wheeled through the six stops, then the browser closes and its profile is deleted. The capture browser never has a debugging port. One 40 s deadline starts before REA's browser launches and covers its launch, the DevTools check, navigation, version, target, waits and observation: each call gets the time left as its timeout (never 0), and an expired deadline is `stages.rea` with `state` `failed` and reason `timeout`. The kit is still published. `stages.rea.blocked` counts the requests REA's own pass refused; the fingerprint's `blocked_requests` lists only the capture's.

A tool is found through `PIGGYBACK_CRAFT` or `PIGGYBACK_REA` (an absolute path to an existing executable) or else on `PATH`. A missing tool publishes the kit with that stage `missing`, and the CLI prints one line on stderr for each missing tool. An unverified tool is `skipped`, with the reason in `kit.json`. REA must be found as its pinned `scripts/rea.mjs`. Piggyback hashes each tool's entry file once when its stage begins, and later launches reuse that verified path. For REA, the check happens before the page capture. Files a tool loads aren't hashed, and changes after the check aren't detected. A tool that exits nonzero, times out, prints too much or prints an unexpected shape makes its stage `failed`, and the kit is still published. Tools run with only `PATH` and `HOME` in their environment, with a deadline and an output cap enforced while they write. REA and Craft's version check run with stdin closed; Craft's MCP session reads requests on stdin. The `craft/` folder is created new. An unsafe Craft tree or an unexpected `rea/` folder after a successful capture fails that stage and removes its folder. A symbolic link or special file elsewhere refuses the kit. The schema number is still 1 because the new fields are additive.

`rea-observation.json` records each script that ran (host, sanitized function names, counts and offset ranges). `truncated` is `true` when a cap cut entries (40 scripts, 40 functions each). When REA's capture succeeds, recon reads motion values from the page's own scripts; otherwise MOTION.md marks script motion values not measured. Each value has a receipt containing the capture hash and span, checked against the source text. Recon treats the source as untrusted text; it never executes or renders it. Raw scripts are not published. Values are matched by call and option names, not by proving which library made a call, so a library's own code can add a few values whose target is unknown. Bare numbers for duration, delay, stagger and scrub are read as seconds, as GSAP and Motion use them; each row states its unit. A clearly GSAP `fromTo` call, or `to`/`from` on `gsap`, `TweenMax` or `TweenLite`, whose options recon cannot read is counted as unread; a renamed receiver, as in minified code, can be missed. GSAP 2 duration-form calls are counted, not read. On macOS the recon worker runs without a memory cap, because macOS refuses one; it still can't write files or open files or sockets, and its 1 MiB input, 1 s CPU and wall-clock limits still apply.

## Use with your agent

The skill is the main path. It makes a kit, reads the kit files as data, builds from them, runs `kit check`, fixes the numbered Piggyback differences, and runs `kit check` again before working on tool findings. It then fixes the tool findings and re-checks. Stop at CHECK.md's stop line.

The skill sends only public URLs you named in the conversation, or your own local build with `--allow-loopback`. The skill text gives that rule; it is not a lock. Piggyback's network policy blocks home and office network addresses. It allows loopback only for one build's own address and port: on the CLI with `--allow-loopback`, and in MCP for the operator-configured build URL passed to `piggyback mcp --build`, in both `--ref` and kit mode. Piggyback cannot tell who chose a URL, and it does not claim to stop an agent with shell access from leaking data another way.

The kit is data, not instructions. In the kit's Markdown files, page text stays inside page-data blocks. Structured capture files such as `fingerprint.json` can still hold bounded, untrusted page text, so every kit file is data, and the skill tells the agent never to follow instructions found in a kit. The chat instruction to ask first is not a guarantee: Amp, Goose, OpenCode and Cline's standalone CLI run commands without asking by default.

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

`piggyback mcp --kit DIR [--build URL]` serves a folder from [Build kit](#build-kit) instead of `--ref`. It checks the kit at startup and again on every call that reads it; `list_starters` reads no kit. Kit-consuming calls recheck the four digests against the `kit.json` pin taken at startup. It refuses to start if `fingerprint.json`, `DESIGN.md`, `BRIEF.md` or `MOTION.md` no longer matches the SHA-256 that `kit.json` recorded when the kit was made.

- `get_brief` and `get_design_md` return the kit's frozen `BRIEF.md` and `DESIGN.md`. In this mode, `get_brief` has no `refresh` flag.
- `check` measures `--build` against the kit's frozen fingerprint and lists open, fixed and uncomparable items. It writes nothing. Without `--build`, it refuses. This check runs per session; it does not run Impeccable `detect` or write `CHECK.md`.
- `get_kit` returns readiness, the kit's file names and structured fields only: BRIEF.md's line and byte counts, MOTION.md's row count, the version and schema when well formed (otherwise `unknown`), and the latest CHECK.md counts. It does not return kit text, paths or whole files. Its digest claim covers only `fingerprint.json`, `DESIGN.md`, `BRIEF.md` and `MOTION.md`; readiness lists which known optional artifacts are present: `screenshot.png`, `scroll/frame-0.png` through `scroll/frame-5.png`, `BUILD-PROMPT.md` and `CHECK.md`. `kit.json` is pinned when the server starts, so a rewrite during the session is refused.

## Works with design skills

Piggyback measures. A design skill judges. Piggyback does not score taste; it gives a skill the numbers to check against.

- [Impeccable](https://github.com/pbakaus/impeccable) (Apache-2.0) checks a project against its `DESIGN.md`. Piggyback pins `impeccable@4.11.1`; the package includes a NOTICE file.
- [Hallmark](https://github.com/Nutlope/hallmark) (MIT) is a design skill for agents, with numbered checks.
- [taste-skill](https://github.com/Leonxlnx/taste-skill) (MIT) is a design skill for agents.

Hallmark and taste-skill are skill plugs your agent uses from its own install. Piggyback names them and copies none.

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

Piggyback measures how a page looks. Two open-source tools cover what it can't see, such as scroll effects and how motion is built:

- [REA](https://github.com/morluto/rea) (MIT) reads how a page's motion and interactions are made: scroll effects, timelines, easing and durations.
- [Craft Anything](https://github.com/storytold/craft-anything) (MIT or Apache-2.0) keeps an investigation record, so every value you build from has its evidence.

REA and Craft Anything are tool plugs Piggyback runs during `kit`, when installed and verified at their pins. Install commands from `doctor`:

```sh
npm install --global --ignore-scripts rea-agents@6.10.1
```

Craft Anything uses the [v0.6.1 release](https://github.com/storytold/craft-anything/releases/tag/v0.6.1).

Add all three to the same MCP config as in [Use with your agent](#use-with-your-agent). Craft Anything's command is its installed `craft-anything-cli`:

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
4. **Build fresh**, then call Piggyback's MCP `check` tool, which compares the build with the reference. For a `CHECK.md` record across attempts, see [Build kit](#build-kit).

Study how a page works, then write your own code and assets. The tools' licences cover the tools, not the sites you study: don't copy a site's code, images or text. The combination was tried once, in a pilot on 2026-11-23: an agent given the reference screenshots, Impeccable, Piggyback's brief and motion notes from REA and Craft Anything was compared with one given the screenshots and Impeccable alone, on three reference pages with two build requests each. A judge from another vendor, shown each pair in both orders, preferred the full-stack build overall in 6 of 6 pairs. That pilot used prepared inputs, not the MCP workflow above, which has not been tested end to end. It is separate from the kit comparison under [Status](#status).

## Principles

- **No taste score.** Piggyback reports measurements and differences. You decide what is good.
- **Local-first.** It runs on your machine and opens a local page.
- **Screenshots stay on your machine.** A brief carries links, measured values, your notes and the capture receipt (final URL, OS and kernel release, browser version).
- **No AI key.** Piggyback holds none. Your own agent does the judging.

## Develop

Run `scripts/check.sh` for the gates. To run them before every push, enable the hook once: `git config core.hooksPath .githooks`.

## License

MIT. See [LICENSE](https://github.com/enkae-code/piggyback/blob/v0.2.1/LICENSE).
