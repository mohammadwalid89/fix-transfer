import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
POOL = Path('/srv/projects/portfolio-builds/ad-poolbuild-20261122')
CAL = Path('/srv/projects/portfolio-builds/ad-cal-20261122/runtime')
STAGE0 = Path('/srv/projects/portfolio-builds/ad-stage0-launch-20261118')
ENGINE = Path('/srv/projects/portfolio-builds/research-engine')


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(obj):
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def filehash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + '\n')
    tmp.replace(path)


def append(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as out:
        out.write(canonical(obj) + '\n')
        out.flush()
        import os
        os.fsync(out.fileno())


def jsonl(path):
    p = Path(path)
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()] if p.exists() else []


def local(path):
    p = Path(path).resolve()
    if not p.is_relative_to(ROOT):
        raise ValueError('output must remain inside study directory')
    return p


def iter_jsonl(path):
    p=Path(path)
    if p.exists():
        with p.open() as stream:
            for line in stream:
                if line.strip(): yield json.loads(line)


def recover_tail(path):
    """Only discard an unterminated final journal write; complete corrupt rows fail closed."""
    p=Path(path)
    if not p.exists(): return 0
    with p.open('r+b') as stream:
        offset=0
        for line in stream:
            if not line.endswith(b'\n'):
                removed=len(line)
                stream.truncate(offset)
                stream.flush()
                __import__('os').fsync(stream.fileno())
                return removed
            json.loads(line)
            offset+=len(line)
    return 0
