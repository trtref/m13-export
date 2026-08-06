"""Test package marker for ``tools/tests/``.

Lets pytest discover CLI integration tests via standard collection (e.g.
``pytest tools/tests/test_build_gain_schedule_cli.py -v``) without having
to add the directory to ``rootdir`` or ``testpaths`` in ``pytest.ini``.
"""
