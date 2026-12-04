import argparse
import sys


def main():
    sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="tujue")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("fetch", "ingest", "load"):
        commands.add_parser(name)
    commands.add_parser("extract").add_argument("--limit", type=int)
    route = commands.add_parser("path")
    route.add_argument("start")
    route.add_argument("end")
    for name in ("introduced", "cooccur", "ask"):
        commands.add_parser(name).add_argument("text")
    args = parser.parse_args()

    if args.command in ("fetch", "ingest"):
        from . import corpus
        getattr(corpus, args.command)()
    elif args.command == "load":
        from . import graph
        graph.load()
    elif args.command == "extract":
        from . import extract
        extract.extract(args.limit)
    else:
        from . import query
        if args.command == "path":
            query.path(args.start, args.end)
        else:
            getattr(query, args.command)(args.text)


if __name__ == "__main__":
    main()
