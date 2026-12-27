"""Blu's cloud brain: models on OpenRouter, for the tasks the admin gives them in Settings › Blu's brain (Siam, 7 Nov).

`openrouter.py` speaks OpenRouter's API; `service.py` (blu-cloud) is the one of Blu's services that reaches it. Only
Blu Engine asks it anything: Blu itself still never goes online, and a task set to a cloud model still goes through the
engine, which falls back to the local model when the cloud cannot answer and says so.
"""
