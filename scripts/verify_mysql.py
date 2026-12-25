"""Exercise the Java API on a dedicated MySQL acceptance schema."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from local import DEFAULT_JAR, agent_service, available_port, java_service
from verify import Client, api, verify, verify_group
from verify_diagnosis import verify as verify_diagnosis


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--jar", type=Path, default=DEFAULT_JAR)
    args = parser.parse_args()
    url = os.environ.get("RELAY_DB_URL", "")
    if not url.startswith("jdbc:mysql:") or "/relay_acceptance" not in url:
        parser.error("Set RELAY_DB_URL to the dedicated MySQL schema relay_acceptance.")
    with TemporaryDirectory(prefix="relay-mysql-test-") as temp:
        root = Path(temp)
        port, agent = available_port(), available_port()
        while port == agent:
            agent = available_port()
        base = f"http://127.0.0.1:{port}"
        settings = {"RELAY_DB_SCHEMA": "schema-mysql.sql", "RELAY_SECURE_COOKIE": "false"}
        group = {**settings, "RELAY_GROUP_MODE": "true", "RELAY_GROUP_USERS": json.dumps({
            "alice": "relay-alice-test", "bob": "relay-bob-test", "carol": "relay-carol-test",
        })}
        agent_env = {"RELAY_OLLAMA_MODEL": "", "RELAY_GRAPH_DB": str(root / "diagnosis.sqlite"),
                     "RELAY_DIAG_RETRIEVAL": "keyword"}
        with ExitStack() as worker:
            worker.enter_context(agent_service(agent, root, agent_env))

            def restart_agent(during=None):
                worker.close()
                if during:
                    during()
                worker.enter_context(agent_service(agent, root, agent_env))

            with java_service(args.jar, port, agent, root, root, {**settings, "RELAY_GROUP_MODE": "false"}):
                client = Client(base)
                path, saved = verify(client)
                verify_diagnosis(client, restart_agent)
            with java_service(args.jar, port, agent, root, root, {**settings, "RELAY_GROUP_MODE": "false"}):
                assert api(Client(base), "GET", path) == saved
            with java_service(args.jar, port, agent, root, root, group):
                verify_group(base)
        print("PASS MySQL: shared listing, concurrent confirmation, history, permissions and restart")


if __name__ == "__main__":
    main()
