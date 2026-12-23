"""The unit of a statement may stand far from its table: used only when the page states a single one."""
from backend.app.qualify.patterns import profit_facts

ROWS = "Profit and Loss for the period ended 31st March 2025\n| PARTICULARS | 31st March 2025 | 31st March 2024 |\n" \
       "| Profit / (loss) for the period | 311.83 | 105.14 |\n"
FILL = "LAKESIDE SYSTEMS LIMITED, registered office, Lakeside road\n" * 6


def amounts(page):
    return {f["fy"]: round(f["amount"]) for f in profit_facts(page)}


def test_the_unit_in_the_letterhead_counts():
    assert amounts("(Fig in Rs. in Lakhs)\n" + FILL + ROWS) == {"2024-25": 31183000, "2023-24": 10514000}


def test_two_units_far_from_the_table_say_nothing():
    assert amounts("(Rs. in Lakhs)\n" + FILL + ROWS + "Order book (Rs. in Crores)\n")["2024-25"] == 312


def test_the_unit_beside_the_table_wins():
    assert amounts("(Rs. in Crores)\n" + FILL + "(Rs. in Lakhs)\n" + ROWS)["2024-25"] == 31183000
