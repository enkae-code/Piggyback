import json
import re
import shlex
import tomllib
import unittest
from pathlib import Path

from piggyback import __version__, tools

ROOT = Path(__file__).resolve().parents[1]


def names_piggyback(target):
    """Whether an install target names piggyback-design; pip and uv fold case, "_" and "."."""
    return re.sub(r"[-_.]+", "-", target.lower()).startswith("piggyback-design")


def mentions_piggyback(token):
    """Whether an argv token names Piggyback once a version or extras suffix is removed."""
    name = re.split(r"[@=\[<>!~;]", token, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", name.lower()) in {"piggyback", "piggyback-design"}


def shell_invocations(text):
    """Split shell snippets at command separators while respecting quotes."""
    parts, start, quote, escaped = [], 0, None, False
    index = 0
    while index < len(text):
        char = text[index]
        if escaped:
            escaped = False
        elif char == "\\" and quote != "'":
            escaped = True
        elif quote:
            if char == quote:
                quote = None
        elif char in "'\"`":
            quote = char
        elif char in ";|\n":
            parts.append(text[start:index].strip())
            if char == "|" and index + 1 < len(text) and text[index + 1] == "|":
                index += 1
            start = index + 1
        elif char == "&":
            parts.append(text[start:index].strip())
            if index + 1 < len(text) and text[index + 1] == "&":
                index += 1
            start = index + 1
        index += 1
    parts.append(text[start:].strip())
    return [part for part in parts if part]


class VersionPinTests(unittest.TestCase):
    def test_shell_invocations_split_outside_quotes(self):
        self.assertEqual(
            shell_invocations('uvx --request "a;b" && uvx piggyback || uvx x | uvx y\nuvx z'),
            ['uvx --request "a;b"', "uvx piggyback", "uvx x", "uvx y", "uvx z"],
        )

    def test_readme_commands_match_the_pins(self):
        pins = {"rea-agents": tools.PINS["rea"]["version"]}
        pins["impeccable"] = tools.PINS["impeccable"]["version"]
        npm_install = "install i in ins inst insta instal isnt isnta isntal isntall add".split()

        clean_install = (ROOT / "scripts/clean_install.py").read_text(encoding="utf-8")
        cli_version = re.search(r"skills@(\d+\.\d+\.\d+)", clean_install).group(1)

        def segments(text):
            """Markdown pieces that share no shell state: each fenced block's body, and outside
            fences each line with the lines its trailing backslash continues. A quote or comment
            in prose can't change how a later command is read (S4-R8-02). They rejoin to text."""
            pieces, fenced, joins = [], False, False
            for line in re.findall(r"[^\n]*\n?", text):
                if line.lstrip().startswith("```"):
                    fenced = not fenced
                    pieces += [line, ""]
                    joins = fenced
                    continue
                if joins:
                    pieces[-1] += line
                else:
                    pieces.append(line)
                body = line.rstrip("\r\n")
                joins = fenced or (len(body) - len(body.rstrip("\\"))) % 2 == 1
            return pieces

        def join_continuations(text):
            # sh deletes a backslash-newline, even inside a word, so the lines join with nothing;
            # not inside a comment, and not when the backslash is itself escaped.
            joined, quote, escaped, comment = [], None, False, False
            index = 0
            while index < len(text):
                char = text[index]
                if (
                    char == "\\"
                    and not (comment or escaped)
                    and index + 1 < len(text)
                    and text[index + 1] in "\r\n"
                ):
                    index += 2 if text[index + 1 : index + 3] != "\r\n" else 3
                    continue
                joined.append(char)
                if comment:
                    if char == "\n":
                        comment = False
                elif escaped:
                    escaped = False
                elif char == "\\" and quote != "'":
                    escaped = True
                elif quote:
                    if char == quote:
                        quote = None
                elif char in "'\"`":
                    quote = char
                # A comment starts a word, and an operator ends the word before it.
                elif char == "#" and (len(joined) == 1 or joined[-2] in " \t\r\n;&|()<>"):
                    comment = True
                index += 1
            return "".join(joined)

        def drift(text):
            """Check each documented install command at its own target boundary."""
            text = "".join(join_continuations(piece) for piece in segments(text))
            bad = []
            for line in text.splitlines():
                for invocation in shell_invocations(line):
                    try:
                        tokens = [
                            token.strip("`.,") for token in shlex.split(invocation, comments=True)
                        ]
                    except ValueError:
                        if re.search(r"\bskills(@\S+)?\s+(add|a|i|install)\b", invocation):
                            bad.append("skills install line doesn't parse")
                        continue
                    for index, token in enumerate(tokens):
                        if (
                            not re.fullmatch(r"skills(?:@\S+)?", token)
                            or index + 1 >= len(tokens)
                            # skills 1.9.0 runs `a`, `i` and `install` with a source as `add`;
                            # with no source, any of them is reported, like a bare `add`.
                            or tokens[index + 1] not in {"add", "a", "i", "install"}
                        ):
                            continue
                        if token != f"skills@{cli_version}":
                            bad.append("skills CLI unpinned or wrong")
                        target = next(
                            (arg for arg in tokens[index + 2 :] if not arg.startswith("-")), None
                        )
                        if target != f"enkae-code/piggyback@v{__version__}":
                            bad.append("Piggyback skill tag unpinned or wrong")
            for snippet in re.findall(r"`([^`]+)`", text) + re.findall(
                r"```(?:sh)?\s*(.*?)```", text, re.DOTALL
            ):
                for invocation in shell_invocations(snippet):
                    try:
                        tokens = [
                            token.strip("`.,") for token in shlex.split(invocation, comments=True)
                        ]
                    except ValueError:
                        continue
                    errors_before, shape_error = len(bad), None
                    for index, token in enumerate(tokens):
                        args = tokens[index + 1 :]
                        # Treat --option=value exactly like two argv tokens.
                        args = [
                            part
                            for arg in args
                            for part in (
                                [arg.split("=", 1)[0], arg.split("=", 1)[1]]
                                if arg.startswith("-") and "=" in arg
                                else [arg]
                            )
                        ]
                        if re.fullmatch(r"uv|uvx|pip(?:\d+(?:\.\d+)?)?|pipx", token):
                            # uv already checked every argument of its pip subcommand.
                            if token == "pip" and index and tokens[index - 1] == "uv":
                                continue
                            spec = f"piggyback-design[measure]=={__version__}"
                            targets = [arg for arg in args if names_piggyback(arg)]
                            # Match in order, allowing options between subcommands.
                            runner = (
                                token == "uvx"
                                or (
                                    token == "uv"
                                    and "tool" in args
                                    and any(word in args for word in ("run", "install"))
                                )
                                or (
                                    token == "pipx"
                                    and any(word in args for word in ("run", "install"))
                                )
                            )
                            if runner and "piggyback" in args:
                                source_options = (
                                    {"--from"} if token in {"uv", "uvx"} else {"--spec"}
                                )
                                source_values = []
                                for offset, arg in enumerate(args):
                                    option, separator, value = arg.partition("=")
                                    if option in source_options:
                                        source_values.append(
                                            value
                                            if separator
                                            else (
                                                args[offset + 1] if offset + 1 < len(args) else ""
                                            )
                                        )
                                if not targets:
                                    targets.append("piggyback")
                                if (
                                    len(source_values) != 1 or source_values[0] != spec
                                ) and not any(target != spec for target in targets):
                                    bad.append(f"{token} install unpinned or wrong: {invocation}")
                            for target in targets:
                                if target != spec:
                                    error = f"{token} install unpinned or wrong: {invocation}"
                                    # Preserve the two diagnostics per scan for standalone pip.
                                    bad.extend([error] * (2 if token == "pip" else 1))
                            # uv, uvx and pipx run Piggyback one way only: `uvx`, then
                            # `--from <spec>` (or `--from=<spec>`), then exactly `piggyback`.
                            if (
                                token in {"uv", "uvx", "pipx"}
                                and any(mentions_piggyback(arg) for arg in args)
                                and not (
                                    token == "uvx" and args[:3] == ["--from", spec, "piggyback"]
                                )
                            ):
                                shape_error = (
                                    shape_error or f"{token} runner shape rejected: {invocation}"
                                )
                        if token == "npm" and args:
                            subcommand_index = next(
                                (
                                    offset
                                    for offset, arg in enumerate(args)
                                    if not arg.startswith("-")
                                ),
                                None,
                            )
                            if (
                                subcommand_index is not None
                                and args[subcommand_index] in npm_install
                            ):
                                for name, pin in pins.items():
                                    # Every target of the install, not just the first.
                                    for target in args[subcommand_index + 1 :]:
                                        named = target == name or target.startswith(name + "@")
                                        if named and target != f"{name}@{pin}":
                                            bad.append(
                                                f"{name} install unpinned or wrong: {invocation}"
                                            )
                            elif subcommand_index is not None and subcommand_index > 0:
                                # Conservative: options-first npm commands naming a plug fail,
                                # even when a target option (for example --prefix) is present.
                                if any(
                                    target == name or target.startswith(name + "@")
                                    for name in pins
                                    for target in args[subcommand_index + 1 :]
                                ):
                                    bad.append(f"npm install unpinned or wrong: {invocation}")
                    # The shape message only joins an invocation with no other error (a7).
                    if shape_error and len(bad) == errors_before and shape_error not in bad:
                        bad.append(shape_error)
            for block in re.findall(r"```json\s*(.*?)```", text, re.DOTALL):
                try:
                    config = json.loads(block)
                except json.JSONDecodeError:
                    if "mcpServers" in block:
                        bad.append("JSON MCP example does not parse")
                    continue
                servers = config.get("mcpServers")
                if not isinstance(servers, dict):
                    continue
                for server in servers.values():
                    if not isinstance(server, dict):
                        continue
                    command, args = server.get("command"), server.get("args")
                    if command == "uvx":
                        if not isinstance(args, list):
                            bad.append("JSON uvx invocation unpinned or wrong")
                            continue
                        short = args[:1] == [f"piggyback-design[measure]=={__version__}"]
                        long = args[:3] == [
                            "--from",
                            f"piggyback-design[measure]=={__version__}",
                            "piggyback",
                        ]
                        if not (short or long):
                            bad.append("JSON uvx invocation unpinned or wrong")
                    elif command == "npx" and (
                        not isinstance(args, list)
                        or "-y" not in args
                        or f"rea-agents@{pins['rea-agents']}" not in args
                    ):
                        bad.append("JSON rea-agents invocation unpinned or wrong")
            for spec in re.findall(r"piggyback-design\[[^\]]+\](?:==[^\s\"'`)]+)?", text):
                if spec.rstrip(".,;:").partition("==")[2] != __version__:
                    bad.append(spec)
            for name, pin in pins.items():
                for version in re.findall(rf"\b{name}@([^\s\"'`)]+)", text):
                    if version.rstrip(".,;:") != pin:
                        bad.append(f"{name}@{version}")
            bad += ["rea-agents (no version)"] * len(re.findall(r"\brea-agents\b(?!@)", text))
            for tag in re.findall(r"enkae-code/piggyback@([^\s`]+)", text):
                if tag.rstrip(".,;:\"'") != f"v{__version__}":
                    bad.append(f"{tag}")
            for tag in re.findall(r"enkae-code/piggyback/blob/v([^/\s`]+)", text):
                if tag.rstrip(".,;:") != __version__:
                    bad.append(f"v{tag}")
            return bad

        for text in (
            'uvx "piggyback-design[measure]" mcp',
            "piggyback-design[measure]==0.2.0",
            "npx -y rea-agents mcp",
            "rea-agents@6.10.0",
            "impeccable@4.11",
            "impeccable@latest",
            "https://github.com/enkae-code/piggyback/blob/v0.2.0/LICENSE",
            "npx skills add enkae-code/piggyback@v0.2.0 --skill piggyback",
            (
                "npx skills@1.9.0 add enkae-code/piggyback --skill piggyback "
                "# enkae-code/piggyback@v0.2.1"
            ),
            'npx "skills" add enkae-code/piggyback@v0.2.1 --skill piggyback',
            "npx skills a enkae-code/piggyback",
            "npx skills@1.9.0 install enkae-code/piggyback --skill piggyback",
            "npx skills@1.9.0 i enkae-code/piggyback --skill piggyback",
            "npx skills@1.9.0 \\\nadd enkae-code/piggyback --skill piggyback",
            "npx skills@1.9.0 ad\\\nd enkae-code/piggyback --skill piggyback",
            "# install the skill \\\nnpx skills@1.9.0 add enkae-code/piggyback --skill piggyback",
            "cd site;# install the skill \\\n"
            "npx skills@1.9.0 add enkae-code/piggyback --skill piggyback",
        ):
            with self.subTest(rejects=text):
                self.assertNotEqual(drift(text), [])
        for text in (
            f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor',
            f"npm install --global --ignore-scripts rea-agents@{pins['rea-agents']}",
            f"Run `npm install --global --ignore-scripts impeccable@{pins['impeccable']}`.",
            f"It is pinned at impeccable@{pins['impeccable']}.",
            f"npx skills@1.9.0 add enkae-code/piggyback@v{__version__} --skill piggyback",
            f'npx skills@1.9.0 add "enkae-code/piggyback@v{__version__}" --skill piggyback',
            f"npx skills@1.9.0 \\\nadd enkae-code/piggyback@v{__version__} --skill piggyback",
            f"npx skills@1.9.0 ad\\\nd enkae-code/piggyback@v{__version__} --skill piggyback",
            f"# install the skill \\\n"
            f"npx skills@1.9.0 add enkae-code/piggyback@v{__version__} --skill piggyback",
            # An escaped backslash doesn't continue the line: sh runs no install here.
            "npx skills@1.9.0 \\\\\nadd enkae-code/piggyback --skill piggyback",
        ):
            with self.subTest(accepts=text):
                self.assertEqual(drift(text), [])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        skill = (ROOT / "skills/piggyback/SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(drift(readme), [])
        self.assertEqual(drift(skill), [])
        for alias in "install i in ins inst insta instal isnt isnta isntal isntall add".split():
            command = f"npm {alias} --global --ignore-scripts impeccable"
            pinned = f"{command}@{pins['impeccable']}"
            with self.subTest(unpinned_npm_alias=alias):
                control = readme + f"\n```sh\n{pinned}\n```\n"
                self.assertEqual(drift(control), [])
                # Both the inline and fenced snippet scans see this command.
                self.assertEqual(
                    drift(readme + f"\n```sh\n{command}\n```\n"),
                    [f"impeccable install unpinned or wrong: {command}"] * 2,
                )
        for command in (
            "npm --global --ignore-scripts i impeccable",
            "npm -g install impeccable",
            "npm --global add impeccable",
        ):
            with self.subTest(options_first_npm=command):
                self.assertNotEqual(drift(readme + f"\n```sh\n{command}\n```\n"), [])
        for command in (
            "python -m pip --disable-pip-version-check install piggyback-design",
            "pip --quiet install piggyback-design",
            "pip3 --quiet install piggyback-design",
            "pipx --quiet install piggyback-design",
            "pip --python /usr/bin/python3 install piggyback-design",
        ):
            with self.subTest(options_first_pip=command):
                errors = drift(readme + f"\n```sh\n{command}\n```\n")
                token = (
                    command.split()[2] if command.startswith("python -m ") else command.split()[0]
                )
                expected = f"{token} install unpinned or wrong: {command}"
                if token == "pip":
                    expected = f"pip install unpinned or wrong: {command}"
                    self.assertEqual(errors, [expected] * 4)
                else:
                    self.assertEqual(errors, [expected] * 2)
        pinned_pip = (
            f"python -m pip --disable-pip-version-check install "
            f'"piggyback-design[measure]=={__version__}"'
        )
        self.assertEqual(drift(readme + f"\n```sh\n{pinned_pip}\n```\n"), [])
        for command in ("npm view impeccable version", "npm ls impeccable"):
            with self.subTest(ordinary_npm=command):
                self.assertEqual(drift(readme + f"\n```sh\n{command}\n```\n"), [])
        options_first_npm = "npm --prefix /x install impeccable"
        self.assertEqual(
            drift(readme + f"\n```sh\n{options_first_npm}\n```\n"),
            [f"npm install unpinned or wrong: {options_first_npm}"] * 2,
        )
        control = f"npm --global --ignore-scripts install impeccable@{pins['impeccable']}"
        self.assertEqual(drift(readme + f"\n```sh\n{control}\n```\n"), [])

        for mutated in (
            readme.replace("@v0.2.1 --skill piggyback", " --skill piggyback", 1),
            # sh runs this untagged install; prose quotes before the fence mustn't hide it.
            readme.replace(
                f"npx skills@1.9.0 add enkae-code/piggyback@v{__version__} --skill piggyback",
                "# install the skill \\\n"
                "npx skills@1.9.0 add enkae-code/piggyback --skill piggyback",
                1,
            ),
            readme.replace(
                "npm install --global --ignore-scripts impeccable@4.11.1",
                "npm install --global --ignore-scripts impeccable",
                1,
            ),
            # pip with no pinned engine, or with the engine but no browser extra.
            readme.replace(
                f'pip install "piggyback-design[measure]=={__version__}"',
                "pip install piggyback-design",
                1,
            ),
            readme.replace(
                f'pip install "piggyback-design[measure]=={__version__}"',
                f'pip install "piggyback-design=={__version__}"',
                1,
            ),
            # pip folds case, "_" and "." to "-": these still name the project.
            readme.replace(
                f'pip install "piggyback-design[measure]=={__version__}"',
                "pip install piggyback_design",
                1,
            ),
            readme.replace(
                f'pip install "piggyback-design[measure]=={__version__}"',
                f'pip install "Piggyback.Design=={__version__}"',
                1,
            ),
            skill.replace(
                f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor',
                f'uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor '
                "uvx piggyback-design[measure] piggyback",
                1,
            ),
        ):
            with self.subTest(existing_mutation=mutated[:80]):
                self.assertNotEqual(drift(mutated), [])
        mutations = (
            (
                f"npx skills@{cli_version} add enkae-code/piggyback@v0.2.1-rc.1 --skill piggyback",
                "rc tag",
            ),
            (
                f"`npm install impeccable@{pins['impeccable']} && npm install impeccable`",
                "second unpinned npm target",
            ),
            (
                f"`npm install --global impeccable@{pins['impeccable']} impeccable`",
                "two targets in one npm install",
            ),
            (
                f'`uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor; '
                'uvx "piggyback-design"`',
                "quoted uvx target",
            ),
            (
                f'`uvx --from "piggyback-design[measure]=={__version__}" piggyback doctor; '
                "uvx piggyback kit`",
                "second uvx invocation",
            ),
            (
                readme.replace(
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback",
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback "
                    "&& npx skills add enkae-code/piggyback",
                    1,
                ),
                "second skills invocation without a tag",
            ),
            (
                readme.replace(
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback",
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback "
                    "&& npx skills@1.9.0 add enkae-code/piggyback --skill piggyback",
                    1,
                ),
                "second skills invocation with the pinned CLI but no tag",
            ),
            (
                readme.replace(
                    '"piggyback-design[measure]==0.2.1",',
                    '"piggyback-design",',
                    1,
                ),
                "bare JSON engine argument",
            ),
            (
                readme.replace(
                    '"piggyback-design[measure]==0.2.1",',
                    '"piggyback-design[measure]",',
                    1,
                ),
                "JSON engine argument without version",
            ),
            (
                readme.replace(
                    '"piggyback-design[measure]==0.2.1",',
                    '"piggyback-design[measure]==0.2.0",',
                    1,
                ),
                "wrong JSON engine version",
            ),
            (
                readme.replace(
                    '"--from", "piggyback-design[measure]==0.2.1", "piggyback",',
                    '"--from", "piggyback-design[measure]", "piggyback",',
                    1,
                ),
                "JSON --from argument without version",
            ),
            (
                readme.replace(
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback",
                    "npx skills@1.9.0 add enkae-code/piggyback@v0.2.1 --skill piggyback\n\n"
                    "```sh\nbunx skills add enkae-code/piggyback\n```",
                    1,
                ),
                "skills install run by another runner without pins",
            ),
            (
                readme.replace('"command": "uvx",', '"command": "uvx"', 1),
                "JSON MCP example that no longer parses",
            ),
            (readme + "\n```sh\npip3 install piggyback-design\n```\n", "pip3 install"),
            (readme + "\n```sh\npipx install piggyback-design\n```\n", "pipx install"),
            (readme + "\n```sh\nuv tool install piggyback-design\n```\n", "uv tool install"),
            (readme + "\n```sh\nuv add piggyback-design\n```\n", "uv add"),
            (
                readme + "\n```sh\npip install piggyback-design # it's the engine\n```\n",
                "pip comment",
            ),
        )
        for mutated, reason in mutations:
            with self.subTest(rejects=reason):
                self.assertNotEqual(drift(mutated), [], reason)
        self.assertEqual(
            drift(readme + f'\n`pip3 install "piggyback-design[measure]=={__version__}"`\n'),
            [],
        )

        spec = f"piggyback-design[measure]=={__version__}"

        def shape_rejected(command):
            """The one message for a pinned runner outside `uvx --from <spec> piggyback`."""
            return [f"{command.split()[0]} runner shape rejected: {command}"]

        unpinned = (
            "pip3 install --index-url https://pypi.example/simple piggyback-design",
            "pipx install --python python3.12 piggyback-design",
            "uv tool install --python 3.12 piggyback-design",
            "uv add --index https://pypi.example/simple piggyback-design",
            "pip3 --quiet install --target ./vendor piggyback-design",
            "pip3 --quiet install packaging piggyback-design",
            "uv --quiet tool install piggyback-design",
            "uv --color always tool install piggyback-design",
            "uv --color always add piggyback-design",
            "uv pip install piggyback-design",
            "python3 -m pip --quiet install --target x piggyback-design",
            "pip3.12 install -i URL piggyback-design",
            "uv tool run --from piggyback-design piggyback doctor",
            "uv tool run piggyback-design",
            "uv run --with piggyback-design piggyback doctor",
            "pipx run --spec piggyback-design piggyback doctor",
            "pipx run piggyback-design",
            "uv tool --color always install piggyback-design",
            "uv pip --color always install piggyback-design",
            "uv tool --quiet install piggyback-design",
            "uv pip --quiet install piggyback-design",
            "uvx --from piggyback-design piggyback doctor",
            "pip3.12 download piggyback-design",
            "pipx inject example piggyback-design",
            "uv tool upgrade piggyback-design",
        )
        for command in unpinned:
            with self.subTest(rejects=command):
                pinned = command.replace("piggyback-design", spec)
                # pip keeps its install shape; uv, uvx and pipx run only as uvx --from.
                runs_pinned = command.split()[0] in {"pip3", "pip3.12", "python3", "uvx"}
                self.assertEqual(
                    drift(readme + f"\n```sh\n{pinned}\n```\n"),
                    [] if runs_pinned else shape_rejected(pinned),
                )
                embedded = readme + f"\n```sh\n{command}\n```\n"
                rule_name = (
                    "uv"
                    if command.startswith("uv ")
                    else "pip"
                    if command.startswith("python3 ")
                    else command.split()[0]
                )
                expected_count = 4 if command.startswith("python3 ") else 2
                self.assertEqual(
                    drift(embedded),
                    [f"{rule_name} install unpinned or wrong: {command}"] * expected_count,
                )

        for runner, option in (
            ("uvx", "--from"),
            ("uv tool run", "--from"),
            ("uv --quiet tool --color always run", "--from"),
            ("pipx run", "--spec"),
            ("pipx run --quiet", "--spec"),
        ):
            pinned = f"{runner} {option} {spec} piggyback doctor"
            command = pinned.replace(f" {option} {spec}", "", 1)
            with self.subTest(rejects=command):
                self.assertEqual(
                    drift(readme + f"\n```sh\n{pinned}\n```\n"),
                    [] if runner == "uvx" else shape_rejected(pinned),
                )
                self.assertEqual(
                    drift(readme + f"\n```sh\n{command}\n```\n"),
                    [f"{runner.split()[0]} install unpinned or wrong: {command}"] * 2,
                )

        pinned = f"uvx --from {spec} --with {spec} piggyback doctor"
        self.assertEqual(drift(readme + f"\n```sh\n{pinned}\n```\n"), shape_rejected(pinned))
        runner_commands = (
            f"uv tool install --from={spec} piggyback",
            f"uv run --with={spec} piggyback doctor",
            f"uvx --from={spec} piggyback doctor",
            f"uv tool run --from={spec} piggyback doctor",
        )
        for command in runner_commands:
            with self.subTest(rejects_unpinned_equals_value=command):
                accepted = readme + f"\n```sh\n{command}\n```\n"
                expected = [] if command.startswith("uvx ") else shape_rejected(command)
                self.assertEqual(drift(accepted), expected)
                changed = accepted.replace(spec, spec.split("==")[0], 1)
                self.assertEqual(
                    len(drift(changed)),
                    3 + len(expected),
                    f"changed source/with value must be rejected: {command}",
                )
        wrong_source = "uvx --from unrelated-package --with " + spec + " piggyback doctor"
        rejected_wrong_source = readme + f"\n```sh\n{wrong_source}\n```\n"
        self.assertEqual(len(drift(rejected_wrong_source)), 2)

        pinned_runners = (
            f"uvx --from {spec} piggyback doctor",
            f"uv tool run --from {spec} piggyback doctor",
            f"uv tool install --from {spec} piggyback",
            f"pipx run --spec {spec} piggyback doctor",
            f"pipx install --spec {spec} piggyback",
        )
        for accepted_command in pinned_runners:
            with self.subTest(rejects_missing_source=accepted_command):
                accepted = readme + f"\n```sh\n{accepted_command}\n```\n"
                self.assertEqual(
                    drift(accepted),
                    [] if accepted_command.startswith("uvx ") else shape_rejected(accepted_command),
                )
                rejected_command = accepted_command.replace(f"--from {spec} ", "").replace(
                    f"--spec {spec} ", ""
                )
                rejected = accepted.replace(accepted_command, rejected_command, 1)
                self.assertEqual(len(drift(rejected)), 2)
        for command in (
            f"uvx --from {spec} piggyback doctor",
            f"uvx --from={spec} piggyback doctor",
        ):
            with self.subTest(accepts_named_source=command):
                self.assertEqual(drift(readme + f"\n```sh\n{command}\n```\n"), [])
        # S4-R34-01: each is `uvx --from <spec> piggyback doctor` with one thing changed.
        for command in (
            f"uvx piggyback doctor --from {spec}",
            f"uv tool run piggyback doctor --from {spec}",
            f"uv tool install piggyback --from {spec}",
            f"pipx run piggyback doctor --spec {spec}",
            "uvx piggyback@latest doctor",
            f"uvx --from {spec} piggyback@latest doctor",
            f"uvx --from {spec} piggyback=={__version__} doctor",
            f"uvx --with {spec} piggyback==1.0 doctor",
            f"pipx install {spec}",
        ):
            with self.subTest(rejects_runner_shape=command):
                self.assertEqual(
                    drift(readme + f"\n```sh\n{command}\n```\n"), shape_rejected(command)
                )
        second_source = f"uvx --from {spec} --from {spec} piggyback doctor"
        self.assertEqual(
            drift(readme + f"\n```sh\n{second_source}\n```\n"),
            [f"uvx install unpinned or wrong: {second_source}"] * 2,
        )
        missing_sources = (
            f"uvx --with {spec} piggyback doctor",
            f"uvx --with={spec} piggyback doctor",
            f"uvx -w {spec} piggyback doctor",
            f"uv tool run --with {spec} piggyback doctor",
            f"uv tool install --with {spec} piggyback",
        )
        for command in missing_sources:
            with self.subTest(rejects_dependency_instead_of_source=command):
                self.assertEqual(len(drift(readme + f"\n```sh\n{command}\n```\n")), 2)
        command = pinned.replace(f"--with {spec}", "--with Piggyback_Design")
        with self.subTest(rejects=command):
            self.assertEqual(
                drift(readme + f"\n```sh\n{command}\n```\n"),
                [f"uvx install unpinned or wrong: {command}"] * 2,
            )

        controls = (
            f"pip3 install --index-url URL {spec}",
            f"pip3 --quiet install --target ./vendor {spec}",
            f"pip3 --quiet install packaging {spec}",
            f"python3 -m pip --quiet install --target x {spec}",
            f"pip3.12 install -i URL {spec}",
            "pip3 install packaging",
            "uv tool uninstall ruff",
        )
        for command in controls:
            with self.subTest(accepts=command):
                self.assertEqual(drift(readme + f"\n```sh\n{command}\n```\n"), [])
        for command in (
            f"pipx install --python python3.12 {spec}",
            f"uv tool install --python 3.12 {spec}",
            f"uv add --index URL {spec}",
            f"uv --quiet tool install {spec}",
            f"uv pip install --index URL {spec}",
        ):
            with self.subTest(rejects_runner_shape=command):
                self.assertEqual(
                    drift(readme + f"\n```sh\n{command}\n```\n"), shape_rejected(command)
                )

    def test_measure_extra_and_skill_name_the_tested_playwright_version(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())
        requirements = project["project"]["optional-dependencies"]["measure"]

        self.assertEqual(len(requirements), 1)
        match = re.fullmatch(r"playwright==(\d+\.\d+\.\d+)", requirements[0])
        if match is None:
            self.fail(f"measure extra must pin Playwright exactly: {requirements}")
        version = match.group(1)
        skill = (ROOT / "skills/piggyback/SKILL.md").read_text()
        self.assertIn(f"Playwright {version}", skill)

    def test_skill_uvx_commands_and_project_version_match_package_version(self):
        skill = (ROOT / "skills/piggyback/SKILL.md").read_text()
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())
        commands = re.findall(r"\buvx\b[^\n]*", skill)

        self.assertTrue(commands, "the skill must document uvx commands")
        for command in commands:
            with self.subTest(command=command):
                self.assertIn(f"piggyback-design[measure]=={__version__}", command)
        self.assertEqual(project["project"]["version"], __version__)


if __name__ == "__main__":
    unittest.main()
