"""Minimal real LangGraph onboarding example; needs no model API key."""
import argparse
import json
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from recoverai import RecoverAI


class State(TypedDict):
    value: int


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fail",action="store_true",help="Inject a real timeout")
    args=parser.parse_args()

    def step(state):
        if args.fail:
            raise TimeoutError("deliberate quickstart timeout")
        return {"value":state["value"]+1}

    graph=StateGraph(State).add_node("increment",step).add_edge(START,"increment").add_edge("increment",END).compile()
    code=0
    with RecoverAI(build="quickstart-v1") as recover:
        app=recover.instrument(graph)
        try:
            print(json.dumps(app.invoke({"value":1})))
        except TimeoutError:
            print("Injected timeout. Inspect the failed execution in RecoverAI.")
            code=2
    print(json.dumps(recover.stats()))
    return code


if __name__=="__main__":
    raise SystemExit(main())
