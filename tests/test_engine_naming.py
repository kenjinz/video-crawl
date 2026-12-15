"""engine.naming: titles to safe, unique file names (spec G7, builder calls)."""

from engine.naming import NameAllocator, clean_title, title_to_filename


def test_clean_title_strips_matching_site_suffix():
    assert clean_title("Rainy Harbor – Example Site", "example site") == "Rainy Harbor"
    assert clean_title("Rainy Harbor | Example Site", "Example Site") == "Rainy Harbor"
    assert clean_title("  Rainy Harbor - Example Site ", "Example Site") == "Rainy Harbor"


def test_clean_title_keeps_suffix_that_is_not_site_name():
    assert clean_title("Rainy Harbor - Part 2", "Example Site") == "Rainy Harbor - Part 2"
    assert clean_title("Rainy Harbor - Example Site", "") == "Rainy Harbor - Example Site"


def test_filename_is_safe_and_bounded():
    assert title_to_filename('a/b:c?') == "abc.mp4"
    assert len(title_to_filename("x" * 300)) == 150 + len(".mp4")
    assert title_to_filename("???") == "video.mp4"
    assert title_to_filename("Tab\tand  spaces\n") == "Tab and spaces.mp4"


def test_allocator_numbers_repeats_within_a_run():
    names = NameAllocator()
    assert [names.allocate("Part 1") for _ in range(3)] == [
        "Part 1", "Part 1 (2)", "Part 1 (3)"]
    assert NameAllocator().allocate("Part 1") == "Part 1"
