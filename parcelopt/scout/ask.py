"""Ask an AI assistant about one parcel; the answer is stored as a note of the parcel.

The assistant is opencode (`opencode run`) with the default model of the user's opencode configuration. Optional
environment variables:
  PARCELOPT_ASSISTANT        'opencode' (default) or 'claude' (Claude Code, `claude -p`)
  PARCELOPT_ASSISTANT_MODEL  model for opencode in the form provider/model (default: opencode's own default)

The parcel card is written to a temporary file that is attached to the question (long JSON cannot travel safely as a
command-line argument through the Windows npm shim). The assistant runs in a temporary folder, without auto-approved
permissions, so it only reads the card; it uses the assistant's usage.
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .decide import add_note, history
from .rank import find

PROMPT = """You are helping review a parcel in Example District (Example City) as a possible development opportunity for the parcelopt
machine (one plan for the whole parcel, several homes on own plots, Example District art. 13 rules). Answer briefly and concretely,
in the language of the question. Say when something cannot be known from these data. Do not use tools: everything you
need is in this file.

Parcel card (parameters by family, the potential is an upper bound):
{card}

Decisions so far: {history}

Question: {question}
"""
INSTRUCTION = 'Read the attached file and answer the question at its end.'


def assistant():
    return os.environ.get('PARCELOPT_ASSISTANT', 'opencode').strip().lower()


def _run_opencode(prompt_file, workdir, timeout):
    exe = shutil.which('opencode')
    if not exe:
        raise RuntimeError('opencode is not installed or not on the PATH')
    argv = [exe, 'run', INSTRUCTION, '-f', str(prompt_file), '--format', 'json']
    model = os.environ.get('PARCELOPT_ASSISTANT_MODEL')
    if model:
        argv += ['-m', model]
    r = subprocess.run(argv, cwd=workdir, capture_output=True, text=True, encoding='utf8', errors='replace', timeout=timeout)
    texts, used = [], None
    for line in r.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        part = ev.get('part') or {}
        if ev.get('type') == 'text' and part.get('text'):
            texts.append(part['text'])
    answer = '\n'.join(texts).strip()
    if not answer:
        raise RuntimeError(f'opencode gave no answer (exit {r.returncode}): {(r.stderr or r.stdout)[-500:]}')
    return answer


def _run_claude(prompt_file, workdir, timeout):
    exe = shutil.which('claude')
    if not exe:
        raise RuntimeError('Claude Code (claude) is not installed or not on the PATH')
    r = subprocess.run([exe, '-p', Path(prompt_file).read_text(encoding='utf8')], cwd=workdir, capture_output=True,
                       text=True, encoding='utf8', errors='replace', timeout=timeout)
    return (r.stdout or r.stderr).strip()


def ask(store, ref, question, snapshot=None, timeout=600):
    f = find(store, ref, snapshot)
    card = {k: v for k, v in f.items() if k not in ('addresses',)}
    prompt = PROMPT.format(card=json.dumps(card, ensure_ascii=False, default=str, indent=1),
                           history=json.dumps(history(store, f['id']), ensure_ascii=False, default=str), question=question)
    name = assistant()
    run = {'opencode': _run_opencode, 'claude': _run_claude}.get(name)
    if run is None:
        raise ValueError(f"unknown assistant {name!r}: use 'opencode' or 'claude'")
    with tempfile.TemporaryDirectory(prefix='parcelopt-ask-') as tmp:
        prompt_file = Path(tmp) / 'parcel_question.md'
        prompt_file.write_text(prompt, encoding='utf8')
        answer = run(prompt_file, tmp, timeout)
    add_note(store, f, f'Q: {question}\nA: {answer}', source=name)
    return answer
