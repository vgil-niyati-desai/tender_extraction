"""The financial category in its sealed run: read() one tender with the app, score() it against the key (integration/CATEGORY_RUN_CONTRACT.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpf_terms  # noqa: E402


def read(files, out):
    return cpf_terms.read(files, out)


def score(key, got):
    return cpf_terms.score("price_rules", key, got, lines=True)
