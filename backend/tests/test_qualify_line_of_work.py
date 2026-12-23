"""Years in a line of work are shown by a line that names the work, never by a letterhead."""
import pytest

from backend.app.qualify.checks import line_of_work


@pytest.mark.parametrize("line", ["TO WHOMSOEVER IT MAY CONCERN", "To whomsoever it may concern", "Website: www.harbour.example", "Plot 4, IT Park, Baner Road", "mail: it.cell@harbour.example"])
def test_must_not_read_a_letterhead_as_it_work(line):
    assert line_of_work(line, "Information Technology and software services") is None


def test_the_line_must_name_making_software_when_that_is_the_field():
    page = "To whom it may concern\nSupply of software licences for the pilots\nDesign and development of the ferry ticketing software"
    assert line_of_work(page, "software development") == "Design and development of the ferry ticketing software"
    assert line_of_work(page, "Information Technology") == "Supply of software licences for the pilots"
