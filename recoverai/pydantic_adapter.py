"""Pydantic AI graph-step observation, not native replay or per-tool tracing."""
import asyncio
from importlib.metadata import version

from pydantic_ai import Agent, RunCancelled
from pydantic_graph import End

from .adapters import adapter_session

FRAMEWORK = "pydantic-ai"


def step_name(node):
    if Agent.is_user_prompt_node(node):
        return "user-prompt"
    if Agent.is_model_request_node(node):
        return "model-request"
    if Agent.is_call_tools_node(node):
        return "response-and-tools"
    return None


async def drive(agent, prompt, session=None, **kwargs):
    """Drive the documented native iterator exactly once; preserve its result."""
    previous = None
    async with agent.iter(prompt, **kwargs) as run:
        node = run.next_node
        while not isinstance(node, End):
            attempt = None
            if session is not None:
                try:
                    label = step_name(node)
                    if label is None:
                        session.gap()
                        previous = None
                    else:
                        attempt = session.start_step(label, depends_on=(previous,) if previous else ())
                except Exception:
                    session.gap()
                    previous = None
            try:
                node = await run.next(node)
            except (asyncio.CancelledError, RunCancelled):
                if session is not None:
                    session.gap()
                raise
            except Exception as error:
                if attempt is not None:
                    session.fail_step(attempt, error)
                raise
            except BaseException:
                if session is not None:
                    session.gap()
                raise
            else:
                if attempt is not None:
                    session.complete_step(attempt)
                    previous = attempt
        return run.result


async def run_pydantic(sink, build, agent, prompt, **kwargs):
    """Observe real graph steps without changing model, tools, or tracing policy."""
    with adapter_session(sink, framework=FRAMEWORK, version=version("pydantic-ai-slim"),
                         build=build) as session:
        try:
            result = await drive(agent, prompt, session, **kwargs)
        except RunCancelled:
            session._finish("interrupted")
            raise
        if result is None:
            session.gap()
            session._finish("interrupted")
        return result
