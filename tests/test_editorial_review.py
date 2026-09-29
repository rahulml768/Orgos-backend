from app.services.content.editorial import constraints


def test_structure_length_and_ending_are_checked_in_code():
    issues = constraints("# Draft\n\nToo short.",
                         "One paragraph of 60 to 80 words. End exactly: Send a photo.")
    assert len(issues) == 3
    assert constraints("## One\n\nCopy.", "Use three useful section headings.")
