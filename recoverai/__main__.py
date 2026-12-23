import argparse
import json
from pathlib import Path

from .storage import make_engine, migrate, create_owner


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init", "serve", "owner"])
    parser.add_argument("--database")
    args = parser.parse_args()
    if args.database is None:
        Path(".recoverai").mkdir(exist_ok=True)
    engine = make_engine(args.database or "sqlite:///.recoverai/trace.db")
    if args.command == "init":
        migrate(engine)
    elif args.command == "owner":
        owner, token = create_owner(engine)
        print(json.dumps({"owner": owner, "token": token}))
    else:
        from .api import create_app
        import uvicorn
        uvicorn.run(create_app(engine), host="127.0.0.1", port=8765, access_log=False)


if __name__ == "__main__":
    main()
