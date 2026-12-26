import argparse
import json
import os
from pathlib import Path


def database_url(explicit=None):
    if explicit:
        return explicit
    if os.environ.get("RECOVERAI_DATABASE_URL"):
        return os.environ["RECOVERAI_DATABASE_URL"]
    if os.environ.get("RECOVERAI_POSTGRES_HOST"):
        from sqlalchemy import URL
        password = os.environ.get("RECOVERAI_POSTGRES_PASSWORD")
        if not password:
            raise ValueError("RECOVERAI_POSTGRES_PASSWORD is required")
        return URL.create("postgresql+psycopg", username="recoverai", password=password,
                          host=os.environ["RECOVERAI_POSTGRES_HOST"], database="recoverai")
    Path(".recoverai").mkdir(exist_ok=True)
    return "sqlite:///.recoverai/trace.db"


def main():
    parser = argparse.ArgumentParser(description="RecoverAI local trace and recovery service")
    parser.add_argument("command", choices=["init", "serve", "owner", "start", "doctor", "demo"])
    parser.add_argument("--database", help="Override the database configuration (prefer environment for secrets)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--framework",choices=["python","langgraph","langchain","openai-agents","pydantic-ai","crewai"],default="python",help="Framework for doctor or demo")
    parser.add_argument("--json",action="store_true",help="Output doctor or demo results as JSON")
    parser.add_argument("--fail", action="store_true", help="Inject a deliberate timeout in the local demo")
    parser.add_argument("--rotate-owner",help="Replace existing owner credential using trusted local database access (owner command only)")
    args = parser.parse_args()
    if args.rotate_owner and args.command!="owner":
        parser.error("--rotate-owner is only valid with the owner command")
    if args.fail and args.command != "demo":
        parser.error("--fail is only valid with the demo command")
    if args.command == "demo":
        from .demo import demo
        raise SystemExit(demo(args.framework, args.fail, args.json))
    if args.command=="doctor":
        from .doctor import doctor
        raise SystemExit(doctor(args.framework,args.json))
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    try:
        from .storage import make_engine, migrate, create_owner, rotate_owner
    except ModuleNotFoundError:
        parser.exit(2, "Install the server extra: pip install recoverai[server]\n")
    try:
        url = database_url(args.database)
    except ValueError as exc:
        parser.exit(2, str(exc) + "\n")
    engine = make_engine(url)
    try:
        if args.command in ("init", "start"):
            migrate(engine)
        if args.command == "owner":
            if args.rotate_owner:
                result=rotate_owner(engine,args.rotate_owner)
                if result is None:
                    parser.exit(2,"Owner ID not found\n")
                print(json.dumps(result))
            else:
                owner, token = create_owner(engine)
                print(json.dumps({"owner": owner, "token": token}))
        elif args.command in ("start", "serve"):
            try:
                from .api import create_app
                import uvicorn
            except ModuleNotFoundError:
                parser.exit(2, "Install the server extra: pip install recoverai[server]\n")
            uvicorn.run(create_app(engine), host=args.host, port=args.port, access_log=False, proxy_headers=False)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
