import os
from pathlib import Path

from dotenv import load_dotenv
from loguru import logger

# Load environment variables from .env file if it exists
load_dotenv()

# Paths
PROJ_ROOT = Path(__file__).resolve().parents[1]
logger.info(f"PROJ_ROOT path is: {PROJ_ROOT}")

DATA_DIR = PROJ_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
INTERIM_DATA_DIR = DATA_DIR / "interim"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
EXTERNAL_DATA_DIR = DATA_DIR / "external"

# PowerFactory installation (override with POWERFACTORY_INSTALL_PATH in .env)
POWERFACTORY_INSTALL_PATH = os.getenv(
    "POWERFACTORY_INSTALL_PATH", r"C:\Program Files\DIgSILENT\PowerFactory 2023 SP3"
)
POWERFACTORY_PYTHON_VERSION = os.getenv("POWERFACTORY_PYTHON_VERSION", "3.10")

POWERGRID_DIR = PROJ_ROOT / "Create_PowerGrid"
REPORTS_DIR = PROJ_ROOT / "reports"
FIGURES_DIR = REPORTS_DIR / "figures"
PLOT_STYLES = PROJ_ROOT / "plot_styles"

# If tqdm is installed, configure loguru with tqdm.write
# https://github.com/Delgan/loguru/issues/135
try:
    from tqdm import tqdm

    logger.remove(0)
    logger.add(lambda msg: tqdm.write(msg, end=""), colorize=True)
except ModuleNotFoundError:
    pass
