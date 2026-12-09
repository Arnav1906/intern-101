"""Append a 5-column row to chat-contexts/INDEX.md."""

import sys
import argparse
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib.utils import get_chat_contexts_dir, write_file

HEADER = "| Date | Title | File | Summary | Ticket |"
SEPARATOR = "|---|---|---|---|---|"


def _cell(text, limit):
    return " ".join(text.split()).replace("|", "-")[:limit]


def _upgrade_header(content):
    lines = content.rstrip().split("\n")
    for i, line in enumerate(lines):
        if line.startswith("| Date |"):
            lines[i] = HEADER
            if i + 1 < len(lines) and set(lines[i + 1].strip()) <= set("|-: "):
                lines[i + 1] = SEPARATOR
            break
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", required=True)
    parser.add_argument("--title", required=True)
    parser.add_argument("--filename", required=True)
    parser.add_argument("--summary", required=True)
    parser.add_argument("--ticket", default="")
    parser.add_argument("--root", default=".")
    argv = sys.argv[1:]
    if argv == ["--stdin"]:
        # Titles come from session text; JSON on stdin keeps the shell from expanding it
        values = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        argv = [f"--{key}={value}" for key, value in values.items()]
    args = parser.parse_args(argv)

    ctx_dir = get_chat_contexts_dir(Path(args.root))
    idx_path = ctx_dir / "INDEX.md"
    title = _cell(args.title, 150)
    summary = _cell(args.summary, 300)
    ticket = _cell(args.ticket, 60)
    row = f"| {args.date} | {title} | `{args.filename}` | {summary} | {ticket} |"

    if not idx_path.exists():
        write_file(idx_path, "\n".join(["# Chat Context Index", "", HEADER, SEPARATOR, row]) + "\n")
    else:
        content = idx_path.read_text(encoding="utf-8")
        if f"`{args.filename}`" not in content:
            write_file(idx_path, _upgrade_header(content) + "\n" + row + "\n")

    print(f"INDEXED:{args.filename}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"ERROR:{e}", file=sys.stderr)
        sys.exit(1)
