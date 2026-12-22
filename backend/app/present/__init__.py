"""Display text for the tender-analysis UI, written by LLMThing into display.json next to rubric.json.

- ``guard``     number guard: every figure in generated text must appear in the row's source data
- ``generate``  batched LLMThing requests and the display.json document
- ``service``   per-job generation, reading (with staleness) and the post-extraction hook
- ``cli``       ``python -m backend.app.present.cli --job <id> | --all [--model M] [--force] [--out DIR]``
"""
