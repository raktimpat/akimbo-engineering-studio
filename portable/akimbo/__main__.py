import argparse
import os
from pathlib import Path
from .state import Blocked, State
from .runner import Coordinator

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description="Akimbo Engineering Studio (Linux)")
    parser.add_argument("command",choices=["run","serve","recover","pause","resume","status"])
    parser.add_argument("--trigger",choices=["manual","scheduled"],default="manual")
    parser.add_argument("--confirmed-stopped",action="store_true")
    args=parser.parse_args()
    try:
        state=State(os.getenv("STUDIO_STATE_DIR",str(Path.home()/".local/state/akimbo-studio")))
        if args.command=="serve":
            from .dashboard import serve
            serve(state)
        elif args.command=="recover":
            if not args.confirmed_stopped:
                raise Blocked("Confirm previous runner stopped with --confirmed-stopped.")
            state.recover()
        elif args.command in {"pause","resume"}:
            state.set("paused",args.command=="pause")
            state.event("Owner","status","Studio "+("paused" if args.command=="pause" else "resumed"))
        elif args.command=="status":
            import json
            print(json.dumps(state.view(),indent=2))
        else:
            with state.lock():
                state.begin(args.trigger)
                status,summary="failed","Unexpected runner error. Inspect state and remote evidence."
                try:
                    summary=Coordinator(state).run()
                    status="completed"
                except Blocked as e:
                    status,summary="blocked",str(e)
                except KeyboardInterrupt:
                    status,summary="blocked","Operator interrupted run."
                finally:
                    state.finish(status,summary)
                print(status+": "+summary)
                return 0 if status in {"completed","blocked"} else 1
    except Blocked as e:
        print("Blocked: "+str(e))
        return 2
    return 0

if __name__=="__main__":
    raise SystemExit(main())
