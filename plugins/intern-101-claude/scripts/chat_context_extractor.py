"""Clean a Claude Code .jsonl session transcript to lean JSON for the synthesis agent."""

import sys
import json
import re
import os
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from lib.redact import redact

TOOL_KEEP = {
    'Read', 'Write', 'Bash', 'PowerShell', 'Edit', 'NotebookEdit', 'Grep', 'Glob', 'Agent',
    'ExitPlanMode', 'AskUserQuestion', 'WebFetch', 'WebSearch',
}
# Successful output of these is noise: file bodies, or facts already in files_created/updated
NO_SUCCESS_SNIPPET = {'Read', 'Grep', 'Glob', 'Write', 'Edit', 'NotebookEdit'}

REPLY_LIMIT = 3000
USER_LIMIT = 2000
FAILED_RESULT_LIMIT = 600
OK_RESULT_LIMIT = 200
COMMAND_LIMIT = 500
MCP_INPUT_LIMIT = 200
MAX_BYTES = 400_000
HANDOFF_PREFIX = 'intern101-'

HARNESS_TAGS = ('system-reminder|command-name|command-message|local-command-stdout|'
                'local-command-stderr|local-command-caveat|task-notification|agent-message|'
                'user-prompt-submit-hook|ide_opened_file|ide_selection')
AGENT_MESSAGE_PREFIX = 'Another Claude session sent a message:'

SKIP_PHRASES = {
    '[request interrupted by user]', 'continue', 'continue.', 'ok', 'okay',
    'done', 'proceed', 'continue from where you left off.',
    'continue from where you left off',
}


def _is_skill_injection(text):
    if text.startswith("Base directory for this skill:"):
        return True
    if re.match(r'^#\s+.+\n.*##\s+Step', text, re.MULTILINE):
        return True
    return False


def clip(text, limit):
    """Keep both ends of long text; conclusions tend to sit at the end."""
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    return "{} [... {} chars cut ...] {}".format(text[:head], len(text) - limit, text[-tail:])


def _safe(text, limit):
    # Redact before clipping so a secret cannot survive by straddling the cut
    return clip(redact(str(text)), limit)


def _summarise_tool(name, inp):
    if name == 'Read':
        return "Read {}".format(inp.get('file_path', ''))
    if name in ('Write', 'Edit'):
        return "{} {}".format(name, inp.get('file_path', ''))
    if name == 'NotebookEdit':
        return "NotebookEdit {}".format(inp.get('notebook_path', ''))
    if name in ('Bash', 'PowerShell'):
        desc = inp.get('description', '')
        command = _safe(inp.get('command', ''), COMMAND_LIMIT)
        return "{}: {}{}".format(name, desc + " | " if desc else "", command)
    if name == 'Grep':
        return "Grep pattern={}".format(_safe(inp.get('pattern', ''), 60))
    if name == 'Glob':
        return "Glob {} in {}".format(inp.get('pattern', ''), inp.get('path', '')[:40])
    if name == 'Agent':
        label = inp.get('description', '') or inp.get('prompt', '')
        return "Agent: {}".format(_safe(label, 80))
    if name in ('WebFetch', 'WebSearch'):
        label = inp.get('url', '') or inp.get('query', '')
        return "{}: {}".format(name, _safe(label, 80))
    if name.startswith('mcp__'):
        return "{} {}".format(name, _safe(json.dumps(inp, ensure_ascii=False), MCP_INPUT_LIMIT))
    return name


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ' '.join(i.get('text', '') for i in content
                        if isinstance(i, dict) and i.get('type') == 'text')
    return ''


def _record_result(item, meta, call, created, updated):
    name, path, entry = call
    text = _result_text(item.get('content', ''))
    failed = bool(item.get('is_error'))
    if failed:
        entry['failed'] = True
        entry['result'] = _safe(text, FAILED_RESULT_LIMIT)
        return
    if text and name not in NO_SUCCESS_SNIPPET:
        entry['result'] = _safe(text, OK_RESULT_LIMIT)
    if name not in ('Write', 'Edit', 'NotebookEdit') or not path or path in created:
        return
    kind = meta.get('type') if isinstance(meta, dict) else None
    if name == 'Write' and (kind == 'create' or text.startswith('File created successfully')):
        created.append(path)
    elif path not in updated:
        updated.append(path)


def _duration(first_ts, last_ts):
    try:
        first = datetime.fromisoformat(first_ts.replace('Z', '+00:00'))
        last = datetime.fromisoformat(last_ts.replace('Z', '+00:00'))
        minutes = int((last - first).total_seconds()) // 60
    except (ValueError, TypeError):
        return ''
    if minutes >= 1440:
        return "{}d {}h".format(minutes // 1440, minutes % 1440 // 60)
    if minutes >= 60:
        return "{}h {}m".format(minutes // 60, minutes % 60)
    return "{}m".format(minutes)


def _local(ts):
    try:
        return datetime.fromisoformat(ts.replace('Z', '+00:00')).astimezone()
    except (ValueError, TypeError, OSError):
        return None


def _ts_to_hhmm(ts, with_date=False):
    """Local clock time, so it agrees with the times printed by commands."""
    dt = _local(ts)
    if dt is None:
        return '??:??'
    return dt.strftime('%m-%d %H:%M' if with_date else '%H:%M')


def _ts_to_date(ts):
    if not ts:
        return ''
    try:
        dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
        return dt.strftime('%Y-%m-%d')
    except Exception:
        return ts[:10] if len(ts) >= 10 else ''


def _clean_user_text(text):
    # Set aside what the user typed or pasted so tag stripping cannot remove it
    kept = []

    def hold(match):
        kept.append(match.group(2))
        return ' \x00{}\x00 '.format(len(kept) - 1)

    text = re.sub(r'<(command-args|pasted_content|bash-input|bash-stdout|bash-stderr)\b[^>]*>'
                  r'(.*?)</\1\b[^>]*>', hold, text, flags=re.DOTALL)
    # Only tags the harness adds; any other markup is something the user wrote
    text = re.sub(r'<(' + HARNESS_TAGS + r')\b[^>]*>.*?</\1\s*>', '', text, flags=re.DOTALL)
    text = re.sub(r'\x00(\d+)\x00', lambda m: kept[int(m.group(1))], text)
    return text.strip()


def _size(data):
    return len(json.dumps(data, indent=1, ensure_ascii=False).encode('utf-8', 'replace'))


def fit(data, max_bytes=MAX_BYTES):
    """Shrink data until its indented JSON fits, losing the least useful detail first."""
    turns = data['turns']
    tools = [tool for turn in turns for tool in turn.get('tools', [])]
    if _size(data) <= max_bytes:
        return data

    # Success snippets go gradually (shorter, then oldest first): they hold hashes and counts
    successes = [(t, t['result']) for t in tools if 'result' in t and not t.get('failed')]
    for limit in (120, 60):
        if _size(data) <= max_bytes:
            return data
        for tool, result in successes:
            tool['result'] = clip(result, limit)
    step = max(1, len(successes) // 10)
    for start in range(0, len(successes), step):
        if _size(data) <= max_bytes:
            return data
        for tool, _ in successes[start:start + step]:
            tool.pop('result', None)

    originals = [turn.get('text', '') for turn in turns]
    limit = REPLY_LIMIT
    while _size(data) > max_bytes and limit > 300:
        limit = max(300, limit * 3 // 4)
        for turn, text in zip(turns, originals):
            turn['text'] = clip(text, limit)

    if _size(data) > max_bytes:
        for tool in tools:
            if 'result' in tool:
                tool['result'] = clip(tool['result'], 200)
            tool['call'] = clip(tool['call'], 150)

    while _size(data) > max_bytes and len(data['turns']) > 1:
        kept = data['turns']
        # Plain replies go first, then replies with failures; what the user said goes last
        ranks = [2 if turn.get('role') != 'assistant'
                 else int(any(t.get('failed') for t in turn.get('tools', [])))
                 for turn in kept]
        droppable = [i for i, rank in enumerate(ranks) if rank == min(ranks)]
        count = max(1, len(droppable) // 10)
        start = (len(droppable) - count) // 2
        gone = set(droppable[start:start + count])
        data['turns'] = [turn for i, turn in enumerate(kept) if i not in gone]
        data['truncated'] = True
    return data


def cleanup(path):
    """Delete a handoff file this script made; refuse anything else."""
    target = Path(path).resolve()
    if (target.parent != Path(tempfile.gettempdir()).resolve()
            or not target.name.startswith(HANDOFF_PREFIX) or target.suffix != '.json'):
        print("ERROR:not a handoff file: {}".format(target), file=sys.stderr)
        sys.exit(1)
    target.unlink(missing_ok=True)
    print("OK:{}".format(target))


def main():
    args = sys.argv[1:]
    if len(args) == 2 and args[0] == '--cleanup':
        cleanup(args[1])
        return
    use_tmp = '--tmp' in args
    args = [a for a in args if a != '--tmp']
    if len(args) != 1:
        print("ERROR:usage: chat_context_extractor.py <path.jsonl> [--tmp] | --cleanup <file>",
              file=sys.stderr)
        sys.exit(1)

    jsonl_path = Path(args[0]).resolve()
    if not jsonl_path.exists():
        print("ERROR:file not found: {}".format(jsonl_path), file=sys.stderr)
        sys.exit(1)

    session_id = ''
    custom_title = ''
    model = ''
    first_ts = ''
    last_ts = ''
    turns = []
    calls = {}
    files_created, files_updated = [], []
    sessions_seen = set()

    with jsonl_path.open(encoding='utf-8', errors='replace') as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue

            if obj.get('isSidechain', False):
                continue

            t = obj.get('type', '')
            ts = obj.get('timestamp', '')
            if ts:
                if not first_ts or ts < first_ts:
                    first_ts = ts
                if not last_ts or ts > last_ts:
                    last_ts = ts

            sid = obj.get('sessionId', '')
            if sid:
                sessions_seen.add(sid)
                session_id = sid

            if t == 'custom-title':
                custom_title = obj.get('customTitle', '')
                continue
            if t not in ('user', 'assistant'):
                continue

            msg = obj.get('message', {})
            if not isinstance(msg, dict):
                continue
            content = msg.get('content', [])

            if t == 'assistant':
                if not model:
                    model = msg.get('model', '')
                texts, tool_summaries = [], []
                if isinstance(content, list):
                    for item in content:
                        if not isinstance(item, dict):
                            continue
                        ct = item.get('type', '')
                        if ct == 'text':
                            texts.append(item.get('text', ''))
                        elif ct == 'tool_use':
                            name = item.get('name', '')
                            inp = item.get('input', {}) or {}
                            if name in TOOL_KEEP or name.startswith('mcp__'):
                                entry = {'call': redact(_summarise_tool(name, inp))}
                                tool_summaries.append(entry)
                                path = inp.get('file_path') or inp.get('notebook_path') or ''
                                calls[item.get('id', '')] = (name, path, entry)
                elif isinstance(content, str):
                    texts.append(content)

                prose = _safe(' '.join(x for x in texts if x.strip()), REPLY_LIMIT)
                if prose.strip() or tool_summaries:
                    turns.append({
                        'role': 'assistant',
                        'hhmm': ts,
                        'text': prose,
                        'tools': tool_summaries,
                    })

            elif t == 'user':
                if isinstance(content, list):
                    for item in content:
                        if isinstance(item, dict) and item.get('type') == 'tool_result':
                            call = calls.get(item.get('tool_use_id', ''))
                            if call:
                                _record_result(item, obj.get('toolUseResult'), call,
                                               files_created, files_updated)

                if isinstance(content, str):
                    cleaned = _clean_user_text(content)
                elif isinstance(content, list):
                    parts = [
                        _clean_user_text(i.get('text', ''))
                        for i in content
                        if isinstance(i, dict) and i.get('type') == 'text'
                    ]
                    cleaned = ' '.join(p for p in parts if p)
                else:
                    cleaned = ''

                if not cleaned or cleaned.startswith(AGENT_MESSAGE_PREFIX):
                    continue
                if cleaned.lower() in SKIP_PHRASES:
                    continue
                if _is_skill_injection(cleaned):
                    continue
                if re.match(r'^\[image\s*[:#]', cleaned, re.IGNORECASE):
                    continue

                turns.append({
                    'role': 'summary' if obj.get('isCompactSummary') else 'user',
                    'hhmm': ts,
                    'text': _safe(cleaned, USER_LIMIT),
                })

    if not turns:
        print("ERROR:no readable turns in {}".format(jsonl_path), file=sys.stderr)
        sys.exit(1)

    first, last = _local(first_ts), _local(last_ts)
    multi_day = bool(first and last and first.date() != last.date())
    for turn in turns:
        turn['hhmm'] = _ts_to_hhmm(turn['hhmm'], multi_day)

    data = {
        'session_id': session_id,
        'custom_title': redact(custom_title),
        'model': model,
        'date': _ts_to_date(first_ts),
        'first_ts': first_ts,
        'last_ts': last_ts,
        'turns': turns,
        'files_created': files_created,
        'files_updated': files_updated,
        'duration': _duration(first_ts, last_ts),
        'session_count': len(sessions_seen),
        'project_root': os.getcwd(),
        'total_user': sum(1 for t in turns if t['role'] == 'user'),
        'total_assistant': sum(1 for t in turns if t['role'] == 'assistant'),
    }
    data = fit(data)
    if not use_tmp:
        print(json.dumps(data))
        return
    handle, name = tempfile.mkstemp(prefix=HANDOFF_PREFIX, suffix='.json')
    with os.fdopen(handle, 'w', encoding='utf-8', errors='replace') as out:
        json.dump(data, out, indent=1, ensure_ascii=False)
    print("OK:{}".format(name))


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print("ERROR:{}".format(e), file=sys.stderr)
        sys.exit(1)
