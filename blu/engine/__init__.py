"""Blu Engine: OceanBlu's own layer that runs every model (plan v1 section 4; HQ DECISIONS 30 Oct).

Callers name a task, never a model: the task-to-model table picks the model. One big model is loaded at a time;
each caller has limits. Underneath, swappable: llama.cpp (language models), whisper.cpp (speech), ONNX Runtime
(the injection detector, and through sherpa-onnx the voice detector, the live English listener and the voice).

In this build the router and the local runners share one process, `blu-engine`, with no network at all
(PrivateNetwork=yes): no cloud model is used yet. With the first cloud model the router moves out to its own process,
reaching the cloud through the Cloud brain circuit, and the runners stay inside with no network (`blu-run`).
"""
