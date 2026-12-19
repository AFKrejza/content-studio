r"""One small real call, to check the keys and the LangSmith trace.

    .venv\Scripts\python scripts\smoke.py
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langsmith import Client, traceable  # noqa: E402

from studio.llm import ClaudeLLM, LLMError, block, cost_usd  # noqa: E402
from studio.schemas import SeoData  # noqa: E402

trace_errors: list[Exception] = []
client = Client(tracing_error_callback=trace_errors.append)


@traceable(name="smoke-test", client=client)
def run() -> tuple[SeoData, list[dict]]:
    llm = ClaudeLLM()
    data = llm.parse("seo", "You write SEO metadata.",
                     [block("Topic: how to descale a kettle. Return the metadata.")], SeoData)
    return data, llm.drain_usage()


if __name__ == "__main__":
    try:
        seo, usage = run()
    except LLMError as exc:
        sys.exit(f"Failed: {exc}")
    print(seo.model_dump_json(indent=2))
    print(f"cost: ${cost_usd(usage):.5f}  usage: {usage}")
    if os.environ.get("LANGSMITH_TRACING", "").lower() == "true":
        client.flush()
        if trace_errors:
            sys.exit(f"Claude works, but LangSmith did not accept the trace: {trace_errors[0]}")
        print("Trace sent: look for 'smoke-test' in your LangSmith project.")
    else:
        print("Tracing is off (LANGSMITH_TRACING is not true).")
