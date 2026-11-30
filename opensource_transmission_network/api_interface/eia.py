from pathlib import Path
import re

import typer
from loguru import logger
from tqdm import tqdm

from opensource_transmission_network.config import INTERIM_DATA_DIR, PROCESSED_DATA_DIR

import requests
import pandas as pd
import json
import os

URL_PAST_CLEAN_DATA = "https://raw.githubusercontent.com/truggles/EIA_Cleaned_Hourly_Electricity_Demand_Data/5b0ce7e80914680b9b47728aff804caea39c7324/data/release_2020_Oct/balancing_authorities/{BA}.csv"
URL_DEMAND_EIA_API = "https://api.eia.gov/v2/electricity/rto/region-data/data/"
URL_GENSOURCE_EIA_API = "https://api.eia.gov/v2/electricity/rto/fuel-type-data/data/"

EIA_HEADERS = {
    "frequency": "hourly",
    "data": ["value"],
    "facets": {
        "respondent": [
            "CPLE",
            "CPLW",
            "DUK"
        ],
        "type": [
            "D"
        ]
    },
    "start": None,
    "end": None,
    "sort": [
        {
            "column": "period",
            "direction": "desc"
        }
    ],
    "offset": 0,
    "length": 5000
}

EIA_HEADERS_GENERATION = {
    "frequency": "hourly",
    "data": ["value"],
    "facets": {
        "respondent": [
            "CPLE",
            "CPLW",
            "DUK"
        ]
    },
    "start": None,
    "end": None,
    "sort": [
        {
            "column": "period",
            "direction": "desc"
        }
    ],
    "offset": 0,
    "length": 5000
}

app = typer.Typer()

@app.command()
def histsolar(
    apidata_path: Path = INTERIM_DATA_DIR / "EIA" / "appidata-generation-source.csv",
    histdata_path: Path = PROCESSED_DATA_DIR / "Solar.csv",
    force: bool = False
):
    
    if histdata_path.exists() and not force:
        logger.success(f"History data already exists at {histdata_path}")
        df = pd.read_csv(histdata_path, parse_dates=["DS"])

    else:
        logger.info(f"History data does not exist at {histdata_path}. Forming...")
        df_api = api_load(apidata_path, force)

        df = pd.concat([df_past, df_api]).sort_values(by=['DS', 'BA']).reset_index(drop=True)
        
        df = df.pivot(index=['DS'], columns='BA', values='DEMAND')
        df_reset = df.reset_index(drop=True)
        df_reset.columns.name = None
        df.to_csv(histdata_path)

        logger.success(f"History data saved to {histdata_path}")


    return df

@app.command()
def histload(
    apidata_path: Path = INTERIM_DATA_DIR / "EIA" / "appidata.csv",
    pastdata_path: Path = INTERIM_DATA_DIR / "EIA" / "pastdata.csv",
    histdata_path: Path = PROCESSED_DATA_DIR / "Demand.csv",
    force: bool = False
):
    
    if histdata_path.exists() and not force:
        logger.success(f"History data already exists at {histdata_path}")
        df = pd.read_csv(histdata_path, parse_dates=["DS"])

    else:
        logger.info(f"History data does not exist at {histdata_path}. Forming...")
        df_past = pastdata(pastdata_path, force)
        df_api = api_load(apidata_path, force)

        df = pd.concat([df_past, df_api]).sort_values(by=['DS', 'BA']).reset_index(drop=True)
        
        df = df.pivot(index=['DS'], columns='BA', values='DEMAND')
        df_reset = df.reset_index(drop=True)
        df_reset.columns.name = None
        df.to_csv(histdata_path)

        logger.success(f"History data saved to {histdata_path}")


    return df

@app.command()
def api_generation_by_source(
    apidata_path: Path = INTERIM_DATA_DIR / "EIA" / "appidata-generation-source.csv",
    force: bool = False,
    start: str = "2019-01-01T00",
):
    
    if apidata_path.exists() and not force:
        logger.success(f"API data already exists at {apidata_path}")
        df = pd.read_csv(apidata_path)
        
    else:
        logger.info(f"API data does not exist at {apidata_path}. Downloading...")

        params = {
        "api_key": os.getenv("API_KEY"),   
        }

        # Pagination settings
        length = 5000  # Number of records per request
        offset = 0     # Start from the first record
        all_data = []  # List to store all results

        with tqdm(desc="Fetching EIA data") as pbar:
            while True:
                # Update X-Params with current offset and length
                header = EIA_HEADERS_GENERATION.copy()
                header["offset"] = offset
                header["length"] = length
                header["start"] = start

                # Make the request
                response = requests.get(URL_GENSOURCE_EIA_API, params=params, headers={"X-Params": json.dumps(header)})

                if response.status_code != 200:
                    print(f"Error: {response.status_code} - {response.text}")
                    break

                # Parse the response JSON
                data = response.json()
                
                # Check if data exists
                if "response" not in data or "data" not in data["response"] or not data["response"]["data"]:
                    print("No more data to fetch.")
                    break

                # Append data to all_data
                all_data.extend(data["response"]["data"])
                
                # Update progress bar
                pbar.update(len(data["response"]["data"]))

                # Update offset for next page
                offset += length

        df = pd.DataFrame(all_data)

        # assert all value-units are equal to megawatthours
        assert all(df["value-units"] == "megawatthours")

        df.drop(columns=["respondent-name", "value-units"], inplace=True)
        df.rename(columns={"respondent": "BA", "period": "DS"}, inplace=True)

        df.to_csv(apidata_path, index=False)

        logger.success(f"API data saved to {apidata_path}")

    df['DS'] = pd.to_datetime(df['DS'])

    return df

@app.command()
def api_load(
    apidata_path: Path = INTERIM_DATA_DIR / "EIA" / "appidata.csv",
    force: bool = False,
    start: str = "2020-07-02T00",
):
    
    if apidata_path.exists() and not force:
        logger.success(f"API data already exists at {apidata_path}")
        df = pd.read_csv(apidata_path)
        
    else:
        logger.info(f"API data does not exist at {apidata_path}. Downloading...")

        params = {
        "api_key": os.getenv("API_KEY"),   
        }

        # Pagination settings
        length = 5000  # Number of records per request
        offset = 0     # Start from the first record
        all_data = []  # List to store all results

        with tqdm(desc="Fetching EIA data") as pbar:
            while True:
                # Update X-Params with current offset and length
                header = EIA_HEADERS.copy()
                header["offset"] = offset
                header["length"] = length
                header["start"] = start

                # Make the request
                response = requests.get(URL_DEMAND_EIA_API, params=params, headers={"X-Params": json.dumps(header)})

                if response.status_code != 200:
                    print(f"Error: {response.status_code} - {response.text}")
                    break

                # Parse the response JSON
                data = response.json()
                
                # Check if data exists
                if "response" not in data or "data" not in data["response"] or not data["response"]["data"]:
                    print("No more data to fetch.")
                    break

                # Append data to all_data
                all_data.extend(data["response"]["data"])
                
                # Update progress bar
                pbar.update(len(data["response"]["data"]))

                # Update offset for next page
                offset += length

        df = pd.DataFrame(all_data)

        df.drop(columns=["respondent-name", "type", "type-name", "value-units"], inplace=True)
        df.rename(columns={"respondent": "BA", "value": "DEMAND", "period": "DS"}, inplace=True)

        df.to_csv(apidata_path, index=False)

        logger.success(f"API data saved to {apidata_path}")

    df['DS'] = pd.to_datetime(df['DS'])

    return df

@app.command()
def pastdata(
    pastdata_path: Path = INTERIM_DATA_DIR / "EIA" / "pastdata.csv",
    force: bool = False,
):

    if pastdata_path.exists() and not force:
        logger.success(f"Past data already exists at {pastdata_path}")
        df = pd.read_csv(pastdata_path, parse_dates=["DS"])

    else:
        logger.info(f"Past data does not exist at {pastdata_path}. Downloading...")
        df_cple = pd.read_csv(URL_PAST_CLEAN_DATA.format(BA="CPLE"), parse_dates=["date_time"])
        df_cple["BA"] = "CPLE"
        df_cplw = pd.read_csv(URL_PAST_CLEAN_DATA.format(BA="CPLW"), parse_dates=["date_time"])
        df_cplw["BA"] = "CPLW"
        df_duk = pd.read_csv(URL_PAST_CLEAN_DATA.format(BA="DUK"), parse_dates=["date_time"])
        df_duk["BA"] = "DUK"

        # Combine the dataframes vertically
        df = pd.concat([df_cple, df_cplw, df_duk]).reset_index(drop=True)

        # Keep only date_time, BA, and "cleaned demand (MW)"; rename to DS BA DEMAND
        df = df[["date_time", "BA", "cleaned demand (MW)"]].rename(
            columns={"cleaned demand (MW)": "DEMAND", "date_time": "DS"}
        )

        # Save the data
        df.to_csv(pastdata_path, index=False)
        logger.success(f"Past data saved to {pastdata_path}")

    return df


if __name__ == "__main__":
    app()
