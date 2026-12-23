"""Which client a project is for: distinctive name words plus the kind of body, never generic words ('sahakari',
'bank', 'co-operative', 'nagari', 'urban', 'ltd'); one client written two ways is one client."""
from __future__ import annotations

import pytest

from backend.app.qualify.experience import client_identity as I, same_client


@pytest.mark.parametrize("a, b", [
    ("Alpha Mahanagarpalika Karmachari Sahakari Bank Ltd, Alpha", "Beta Sahakari Bank Ltd, Gamma"),
    ("Alpha Mahanagarpalika Karmachari Sahakari Bank Ltd, Alpha", "The Alpha District Central Co-operative Bank Ltd"),
    ("The Delta District Central Co-operative Bank Ltd, Delta", "The Delta Urban Co-op. Bank Ltd, Delta"),
    ("Loknete Ramrao Patil Sahakari Sakhar Karkhana Ltd", "Loknete Shankarrao Jadhav Sahakari Sakhar Karkhana Ltd"),
    ("Epsilon Foods & Feeds Pvt Ltd", "Epsilon Gold Proteins Pvt Ltd"),
    ("Government Medical College, Alpha", "Indira Gandhi Govt. Medical College (IGGMC), Alpha"),
    ("Omega Mahila Sahakari Bank, Alpha", "The Omega Mahila Multi-State Co-op. Society Ltd., Alpha"),
    ("Maharashtra Cooperative Development Corporation Ltd", "Maharashtra State Agricultural Marketing Board"),
    ("Arusha Women in Business SACCOS Ltd", "Njombe SACCOS Ltd"),
])
def test_different_clients_stay_apart(a, b):
    assert same_client(I(a), I(b)) is False


@pytest.mark.parametrize("a, b", [
    ("Wazo Hill SACCOS Ltd, Tanzania", "Wazo Hill Savings & Credit Co-operative Society Ltd, Tanzania"),
    ("TPDC SACCOS Ltd (TPBL Society Ltd), Dar es Salaam", "TPDC SACCOS Ltd, Dar es Salaam"),
    ("Entire Office Systems (Pvt) Ltd", "Entire Office Systems Pvt Ltd. (trading as Fortune Dollar), Harare"),
    ("Goa State Co-operative Bank Ltd, Panaji", "The Goa State Co-operative Bank Ltd, Panaji"),
    ("Dean, Indira Gandhi Govt. Medical College (IGGMC), Nagpur", "Indira Gandhi Govt. Medical College (IGGMC)"),
    ("The City Co-operative Bank Limited, Mysuru", "The City Co-operative Bank Ltd, Mysuru"),
    ("Malawi Agricultural and Industrial Investment Corporation (MAIIC), via the central bank",
     "Reserve Bank of Malawi (FInES Project) for Malawi Agricultural and Industrial Investment Corporation (MAIIC)"),
])
def test_one_client_written_two_ways_is_one(a, b):
    assert same_client(I(a), I(b)) is True


def test_unreadable_names_are_not_decided():
    assert same_client(I("District Central Co-op. Bank (name partly illegible)"), I("Alpha Bank")) is None
