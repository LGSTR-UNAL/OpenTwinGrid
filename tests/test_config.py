from opensource_transmission_network import config


def test_paths_and_powerfactory_settings_exist():
    assert config.DATA_DIR == config.PROJ_ROOT / "data"
    assert isinstance(config.POWERFACTORY_INSTALL_PATH, str)
    assert config.POWERFACTORY_PYTHON_VERSION
