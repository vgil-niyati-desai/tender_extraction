"""Tender evaluation-rubric pipeline (default flow).

Ported from the Bihar iTES engine (ites-cli/lib/rubric.py, doc_extract.py, page_reader.py, llm.py):
text-first page reading with two LLMThing OCR readers, one merged rubric extraction on
gemma-4-26b-a4b, and deterministic validation of everything the model returns.
LLMThing is the only AI backend.
"""
