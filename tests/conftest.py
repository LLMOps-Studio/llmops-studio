"""Test settings: no test reaches a service that runs on this machine."""

import os

from llmops_studio.client.labs import LabClient

# Nothing listens on port 9 here: the gateway and the labs are absent,
# also when a developer runs them locally.
UNREACHABLE = "http://127.0.0.1:9"
for variable in (
    "GATEWAY_URL",
    "OLLAMA_HOST",
    *(env for env, _ in LabClient.LABS.values()),
):
    os.environ[variable] = UNREACHABLE
