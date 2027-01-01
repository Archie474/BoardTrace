"""Report local EDA availability without accessing any editor project."""

import argparse
import json
from pathlib import Path

from ...domain.constraints import Problem
from .source import EasyEda


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True, help="Absolute official CLI path")
    args = parser.parse_args()
    try:
        print(json.dumps(EasyEda(args.cli, None).doctor()))
    except Problem as problem:
        print(json.dumps(problem.error.model_dump(mode="json")))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
