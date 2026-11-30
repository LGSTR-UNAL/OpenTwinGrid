from math import inf
from pathlib import Path

from shapely import LineString
import typer
from loguru import logger
from tqdm import tqdm

import matplotlib.pyplot as plt
from matplotlib import legend
from matplotlib.colors import ListedColormap
import contextily as ctx

import pandas as pd

from opensource_transmission_network.config import FIGURES_DIR, POWERGRID_DIR

app = typer.Typer()

def plot_pumas(gdf, ax=None):
    """
    Plots a GeoDataFrame of PUMAs.
    
    Parameters:
    gdf (GeoDataFrame): The GeoDataFrame containing the PUMA data.
    ax (Axes): The matplotlib Axes object to use for the plot.

    Returns:
    None
    """

    # Reproject to Web Mercator (EPSG:3857) if not already
    if gdf.crs.to_string() != "EPSG:3857":
        gdf_vis = gdf.to_crs("EPSG:3857")
    else:
        gdf_vis = gdf

    # Plot the GeoDataFrame
    if ax is None:
        fig, ax = plt.subplots(figsize=(12, 8))

    # use markers for points
    # also print string values next to markers using the column SUB
    gdf_vis.boundary.plot(ax=ax, zorder = 2, color="black")

    # Set axis off
    ax.axis("off")

    # Add basemap
    ctx.add_basemap(ax, source=ctx.providers.CartoDB.Positron)

    return ax

def plot_ba(gdf, ax=None):
    """
    Plots a GeoDataFrame of BA.
    
    Parameters:
    gdf (GeoDataFrame): The GeoDataFrame containing the BA data.
    ax (Axes): The matplotlib Axes object to use for the plot.

    Returns:
    None
    """

    # Reproject to Web Mercator (EPSG:3857) if not already
    if gdf.crs.to_string() != "EPSG:3857":
        gdf_vis = gdf.to_crs("EPSG:3857")
    else:
        gdf_vis = gdf

    # Plot the GeoDataFrame
    if ax is None:
        fig, ax = plt.subplots(figsize=(12, 8))

    cmap = plt.get_cmap('Set1')
    # Extract the first three colors
    cmap = [cmap(i) for i in range(3)]
    cmap = ListedColormap(cmap)
    gdf_vis.plot(column="NAME", ax=ax, legend=True, zorder=1, cmap = cmap, legend_kwds = {"loc": "lower right"}, alpha=0.5)

    # Set axis off
    ax.axis("off")

    # Add basemap
    ctx.add_basemap(ax, source=ctx.providers.CartoDB.Positron)

    return ax

# this function produces all the necessary plots for the network visualization
@app.command()
def main(
    # ---- REPLACE DEFAULT PATHS AS APPROPRIATE ----
    input_path: Path = POWERGRID_DIR / "Nodes.csv",
    output_path: Path = FIGURES_DIR / "plot.png",
    # -----------------------------------------
):
    # ---- REPLACE THIS WITH YOUR OWN CODE ----
    logger.info("Generating plot from data...")
    for i in tqdm(range(10), total=10):
        if i == 5:
            logger.info("Something happened for iteration 5.")
    logger.success("Plot generation complete.")
    # -----------------------------------------


if __name__ == "__main__":
    app()
