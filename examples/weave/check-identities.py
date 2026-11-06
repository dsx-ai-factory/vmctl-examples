#!/usr/bin/env python3
import json
from pathlib import Path
import sys


def identities(path):
    return {(x['kind'], x['metadata'].get('namespace', ''), x['metadata']['name']): x['metadata']['uid']
            for x in json.loads(Path(path).read_text())['items']}


if __name__ == '__main__':
    before, after = map(identities, sys.argv[1:])
    if not before or before != after:
        raise SystemExit('DPU/cluster/deployment identities changed during reuse')
