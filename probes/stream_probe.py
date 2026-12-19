"""
Probe: sends one test trace to each Galileo log stream in the new project.
Streams are created automatically by name if they don't exist.
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv(".env", override=True)

from galileo import GalileoLogger  # noqa: E402

PROJECT = os.getenv("GALILEO_PROJECT")
STREAMS = [
    os.getenv("GALILEO_PROCUREMENT_DEV_STREAM"),
    os.getenv("GALILEO_PROCUREMENT_PROD_STREAM"),
    os.getenv("GALILEO_FEDERATED_STREAM"),
]


def main() -> int:
    if not PROJECT or not os.getenv("GALILEO_API_KEY"):
        print("ERROR: GALILEO_PROJECT or GALILEO_API_KEY is not set in .env")
        return 1

    failures = 0
    for stream in filter(None, STREAMS):
        try:
            logger = GalileoLogger(project=PROJECT, log_stream=stream)
            logger.start_trace(input=f"stream probe -> {stream}", name="stream-probe")
            logger.add_llm_span(
                input="ping",
                output="pong",
                model="probe",
                name="probe-span",
            )
            logger.conclude(output="probe complete")
            logger.flush()
            print(f"OK    {PROJECT} / {stream}")
        except Exception as exc:  # noqa: BLE001
            failures += 1
            print(f"FAIL  {PROJECT} / {stream}: {exc}")

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())