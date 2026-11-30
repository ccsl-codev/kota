import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kota")
    parser.add_argument("--version", action="store_true")
    commands = parser.add_subparsers(dest="command")
    key = commands.add_parser("pseudonym-key", help="manage the secret key of the person pseudonyms")
    key.add_argument("action", choices=["init"])
    key.add_argument("--path", help="key file (default ~/.config/kota/pseudonym.key)")
    args = parser.parse_args(argv)
    if args.version:
        from kota import __version__

        print(__version__)
        return 0
    if args.command == "pseudonym-key":
        from kota.adapters.identity import PseudonymKeyError, init_key

        try:
            path = init_key(args.path)
        except PseudonymKeyError as error:
            print(f"kota: {error}", file=sys.stderr)
            return 1
        print(f"wrote {path}")
        return 0
    parser.print_help()
    return 0
