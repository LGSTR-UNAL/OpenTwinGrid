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



def plot_network(gdf, minvolt = -inf, gdf_buses=None, show_bus_names=False, straight_lines=False, ax = None):
    """
    Plots a network from a GeoDataFrame with custom colors.
    Parameters:
    gdf (GeoDataFrame): The GeoDataFrame containing the network data.
    custom_colors (list): A list of colors to be used in the custom colormap.
    Returns:
    Axes: The matplotlib Axes object with the plot.
    Notes:
    - The function reprojects the GeoDataFrame to Web Mercator (EPSG:3857) if it is not already in that CRS.
    - The function uses a custom colormap defined by the provided custom_colors.
    - The plot includes a basemap from CartoDB Positron.
    - The 'LINEWIDTH_VIS' column in the GeoDataFrame is used to set the linewidth of the plotted lines.
    - The 'VOLTAGE_CAT' column in the GeoDataFrame is used to set the color of the plotted lines based on the custom colormap.
    """

    gdf_vis = gdf.copy()

    if straight_lines and (gdf_buses is not None):
        # use the L_BUS_GROUP_ID and R_BUS_GROUP_ID for each row of gdf_vis
        # to get corresponding coordinates from gdf_buses
        gdf_vis = gdf_vis.merge(
            gdf_buses["geometry"],
            left_on="L_BUS_GROUP_ID",
            right_index=True,
            suffixes=("", "_L"),
        )
        gdf_vis = gdf_vis.merge(
            gdf_buses["geometry"],
            left_on="R_BUS_GROUP_ID",
            right_index=True,
            suffixes=("", "_R"),
        )

        # create a new geometry column with the line coordinates
        gdf_vis["geometry"] = gdf_vis.apply(
            lambda x: LineString([x.geometry_L, x.geometry_R]), axis=1
        )

    # Reproject to Web Mercator (EPSG:3857) if not already
    if gdf_vis.crs.to_string() != "EPSG:3857":
        gdf_vis = gdf_vis.to_crs("EPSG:3857")

    gdf_vis = gdf_vis[gdf_vis['VOLTAGE'] >= minvolt]


    bins = [-10e5, 0, 100, 200, 300, 1000]  # Define your bins based on the data
    custom_colors = ["red", "blue", "green", "purple", "orange"]
    labels = ["UNKNOWN", "0-100", "100-200", "200-300", ">=300"]
    gdf_vis['value_bin'] = pd.cut(gdf['VOLTAGE'], bins=bins, labels=labels)

    # drop empty bins from custom_colors; look for the labels that are missing
    # and drop corresponding colors by index
    custom_colors = [color for color, label in zip(custom_colors, labels) if label in gdf_vis['value_bin'].unique()]
    labels_exist = [label for label in labels if label in gdf_vis['value_bin'].unique()]

    # remove category from Series[CategoricalDtype] gdf_vis['value_bin'] that are not in labels
    gdf_vis['value_bin'] = gdf_vis['value_bin'].cat.remove_categories(
        set(labels) - set(labels_exist)
    )

    # Define a custom colormap
    custom_cmap = ListedColormap(custom_colors)

    # Plot the GeoDataFrame
    if ax is None:
        fig, ax = plt.subplots(figsize=(12, 8))

    gdf_vis.plot(
        ax=ax,
        linewidth=gdf_vis["LINEWIDTH_VIS"],
        alpha=0.7,
        column="value_bin",
        cmap=custom_cmap,
        legend=True,
        legend_kwds={"loc": "lower right"},
    )
    # gdf_vis.plot(ax=ax, linewidth=2, alpha=0.7, color=gdf_vis.VOLTAGE_CAT.map(custom_colormap), cmap="Set1", legend=True)

    # Set axis off
    ax.axis("off")

    # Add basemap
    ctx.add_basemap(ax, source=ctx.providers.CartoDB.Positron)

    if gdf_buses is not None:
        # only keep gdf_buses_agg rows that exist in either gdf_lines_sub_kv.L_BUS_GROUP_ID or gdf_lines_sub_kv.R_BUS_GROUP_ID
        gdf_buses_vis = gdf_buses[
            gdf_buses.index.isin(gdf_vis.L_BUS_GROUP_ID)
            | gdf_buses.index.isin(gdf_vis.R_BUS_GROUP_ID)
        ]

        plot_buses(gdf_buses_vis, ax = ax, show_bus_names = show_bus_names)

    return ax


def plot_buses(gdf, ax=None, show_bus_names=False, show_bus_ids=False):
    """
    Plots bus locations from a GeoDataFrame on a map.
    Parameters:
    gdf (GeoDataFrame): A GeoDataFrame containing the bus locations with geometry and attributes.
    ax (matplotlib.axes._subplots.AxesSubplot, optional): A matplotlib axis object to plot on. If None, a new figure and axis will be created. Default is None.
    show_bus_names (bool, optional): If True, the bus names from the 'SUB' column of the GeoDataFrame will be displayed next to the markers. Default is False.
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
    gdf_vis.plot(ax=ax, marker="o", color="red", markersize=20, alpha=0.3)
    if show_bus_names:
        for x, y, label in zip(gdf_vis.geometry.x, gdf_vis.geometry.y, gdf_vis.NAME):
            ax.text(x, y, label)
    
    elif show_bus_ids:
        for x, y, label in zip(gdf_vis.geometry.x, gdf_vis.geometry.y, gdf_vis.index):
            ax.text(x, y, label)
    # gdf_vis.plot(ax=ax, linewidth=2, alpha=0.7, color=gdf_vis.VOLTAGE_CAT.map(custom_colormap), cmap="Set1", legend=True)

    # Set axis off
    ax.axis("off")

    # Add basemap
    ctx.add_basemap(ax, source=ctx.providers.CartoDB.Positron)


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
