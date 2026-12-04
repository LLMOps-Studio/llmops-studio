"""The app that uvicorn serves: ``uvicorn llmops_studio.app:app``."""

from llmops_studio.server import StudioApp

app = StudioApp.create()
