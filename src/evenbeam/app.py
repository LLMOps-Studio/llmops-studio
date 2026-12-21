"""The app that uvicorn serves: ``uvicorn evenbeam.app:app``."""

from evenbeam.server import StudioApp

app = StudioApp.create()
