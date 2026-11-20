import gta6fx_contracts


def test_contracts_importable() -> None:
    assert gta6fx_contracts.SCHEMA_VERSION == "1.0.0"
