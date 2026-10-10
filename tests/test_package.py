import gt7telemetry


def test_version_and_parser_version() -> None:
    assert gt7telemetry.__version__ == "0.1.0"
    assert isinstance(gt7telemetry.PARSER_VERSION, int)
    assert gt7telemetry.PARSER_VERSION >= 1
