"""Throwaway, project-scoped read-only refs MCP prototype."""

import argparse
import base64
import json
import re
import sys
from pathlib import Path

NOT_FOUND = "ref not found"
MAX_LINE = 64 * 1024
MAX_ID = 256
FIELDS = {"id", "title", "verdict", "image"}


def _frontmatter(path):
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    if not lines or lines[0] != "---":
        return None
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None
    values = {}
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        if not sep:
            return None
        values[key.strip()] = value.strip().strip("\"'")
    return values


class Refs:
    def __init__(self, vault, project):
        self.vault = vault.resolve()
        self.media = (self.vault / "media").resolve()
        self.project = project.resolve() if project is not None else None
        self.index = {}
        if not self.vault.is_dir() or not self.media.is_dir():
            raise ValueError("vault and media must be directories")
        for path in (self.vault / "refs").glob("*.md"):
            try:
                ref = _frontmatter(path)
            except (OSError, UnicodeError):
                continue
            if (
                ref
                and set(ref) >= FIELDS
                and ref["verdict"] in {"love", "borrow", "avoid"}
                and self._valid_id(ref["id"])
                and ref["image"].startswith("media/")
            ):
                self.index.setdefault(ref["id"], {key: ref[key] for key in FIELDS} | {"path": path})

    @staticmethod
    def _valid_id(value):
        return (
            isinstance(value, str)
            and 1 <= len(value) <= MAX_ID
            and ".." not in value
            and not any(c in value for c in "/\\")
            and re.fullmatch(r"[A-Za-z0-9_-]+", value) is not None
        )

    def _approved(self):
        if self.project is None:
            return set()
        try:
            value = json.loads((self.project / "piggyback-refs.json").read_text(encoding="utf-8"))
            approved = value.get("approved") if isinstance(value, dict) else None
            return (
                set(item for item in approved if self._valid_id(item))
                if isinstance(approved, list)
                else set()
            )
        except (OSError, UnicodeError, ValueError, RecursionError):
            return set()

    def list_refs(self):
        allowed = self._approved()
        return [
            {key: ref[key] for key in ("id", "title", "verdict")}
            for rid, ref in sorted(self.index.items())
            if rid in allowed
        ]

    def get_ref(self, rid):
        if not self._valid_id(rid) or rid not in self.index or rid not in self._approved():
            raise ValueError(NOT_FOUND)
        ref = self.index[rid]
        image = (self.vault / ref["image"]).resolve()
        if not image.is_relative_to(self.media):
            raise ValueError(NOT_FOUND)
        try:
            data = image.read_bytes()
        except OSError:
            raise ValueError(NOT_FOUND) from None
        return {key: ref[key] for key in FIELDS} | {
            "image_base64": base64.b64encode(data).decode("ascii")
        }


def _tools():
    return [
        {
            "name": "list_refs",
            "description": "List this project's approved references.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "get_ref",
            "description": "Read one approved reference and image.",
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
                "additionalProperties": False,
            },
        },
    ]


def _reply(message, refs):
    rid = message.get("id")
    method = message.get("method")
    if (
        not isinstance(message, dict)
        or message.get("jsonrpc") != "2.0"
        or not isinstance(method, str)
    ):
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "error": {"code": -32600, "message": "invalid request"},
        }
    if "id" not in message:
        return None
    if method == "initialize":
        result = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "piggyback-refs", "version": "prototype"},
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": _tools()}
    elif method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": rid,
                "error": {"code": -32602, "message": "params must be an object"},
            }
        name, args = params.get("name"), params.get("arguments", {})
        if not isinstance(args, dict):
            args = {}
        try:
            if name == "list_refs" and not args:
                data = {"refs": refs.list_refs()}
            elif name == "get_ref" and set(args) == {"id"}:
                data = refs.get_ref(args["id"])
            else:
                raise ValueError(NOT_FOUND)
            result = {
                "structuredContent": data,
                "content": [{"type": "text", "text": json.dumps(data)}],
                "isError": False,
            }
        except (ValueError, TypeError):
            result = {"content": [{"type": "text", "text": NOT_FOUND}], "isError": True}
    else:
        return {
            "jsonrpc": "2.0",
            "id": rid,
            "error": {"code": -32601, "message": "method not found"},
        }
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def serve(stdin, stdout, refs):
    while raw := stdin.readline(MAX_LINE + 1):
        if len(raw) > MAX_LINE:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "message too large"},
            }
        else:
            try:
                message = json.loads(raw)
                response = _reply(message, refs) if isinstance(message, dict) else None
            except (ValueError, RecursionError):
                response = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "parse error"},
                }
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--vault", required=True)
    parser.add_argument("--project")
    args = parser.parse_args(argv)
    serve(
        sys.stdin, sys.stdout, Refs(Path(args.vault), Path(args.project) if args.project else None)
    )


if __name__ == "__main__":
    main()
