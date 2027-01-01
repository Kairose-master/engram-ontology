"""Command line: python -m engram_ontology {validate|export|check-evidence} ..."""

import sys


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: python -m engram_ontology {validate|export|check-evidence} ...")
        return 0 if argv else 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "validate":
        from .validate import main as m
    elif cmd == "export":
        from .export_sqlite import main as m
    elif cmd == "check-evidence":
        from .check_evidence import main as m
    else:
        print(f"unknown command: {cmd}", file=sys.stderr)
        return 2
    return m(rest)


if __name__ == "__main__":
    sys.exit(main())
