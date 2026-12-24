import argparse
import json
from pathlib import Path



def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init", "serve", "owner"])
    parser.add_argument("--database")
    args = parser.parse_args()
    try:
        from .storage import make_engine, migrate, create_owner
    except ModuleNotFoundError:
        parser.exit(2, "Install the server extra: pip install recoverai[server]\n")
    if args.database is None:
        Path(".recoverai").mkdir(exist_ok=True)
    engine = make_engine(args.database or "sqlite:///.recoverai/trace.db")
    if args.command == "init":
        migrate(engine)
    elif args.command == "owner":
        owner, token = create_owner(engine)
        print(json.dumps({"owner": owner, "token": token}))
    else:
        try:
            from .api import create_app
            import uvicorn
        except ModuleNotFoundError:
            parser.exit(2, "Install the server extra: pip install recoverai[server]\n")
        uvicorn.run(create_app(engine), host="127.0.0.1", port=8765, access_log=False)


if __name__ == "__main__":
    main()
