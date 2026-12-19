"""
Prints the project ID and log stream IDs for GALILEO_PROJECT
in .env-ready format.
"""
import os
import sys

from dotenv import load_dotenv

load_dotenv(".env", override=True)

from galileo.projects import get_project  # noqa: E402

try:
    from galileo.log_streams import list_log_streams  # noqa: E402
except ImportError:
    list_log_streams = None

ENV_MAP = {
    os.getenv("GALILEO_PROCUREMENT_DEV_STREAM"): "GALILEO_PROCUREMENT_DEV_STREAM_ID",
    os.getenv("GALILEO_PROCUREMENT_PROD_STREAM"): "GALILEO_PROCUREMENT_PROD_STREAM_ID",
    os.getenv("GALILEO_FEDERATED_STREAM"): "GALILEO_FEDERATED_STREAM_ID",
    os.getenv("GALILEO_COPILOT_STREAM"): "GALILEO_COPILOT_STREAM_ID",
}


def main() -> int:
    name = os.getenv("GALILEO_PROJECT")
    project = get_project(name=name)
    if project is None:
        print(f"ERROR: project '{name}' not found for this API key")
        return 1

    current = os.getenv("GALILEO_PROJECT_ID")
    print(f"# Project: {project.name}")
    if current and current != str(project.id):
        print(f"# NOTE: .env GALILEO_PROJECT_ID ({current}) is from a different project, so replace it")
    print(f"GALILEO_PROJECT_ID={project.id}\n")

    if list_log_streams is None:
        print("# list_log_streams is not available in this SDK version.")
        print("# Copy the stream IDs from the UI URL: .../project/<project_id>/log-streams/<stream_id>")
        return 0

    try:
        streams = list_log_streams(project_id=str(project.id))
    except TypeError:
        streams = list_log_streams(project_name=project.name)

    for s in streams:
        var = ENV_MAP.get(s.name)
        if var:
            print(f"{var}={s.id}")
        else:
            print(f"# other stream: {s.name} = {s.id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())