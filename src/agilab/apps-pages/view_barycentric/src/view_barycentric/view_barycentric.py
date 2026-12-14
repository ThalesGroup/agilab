# SPDX-License-Identifier: BSD-3-Clause AND MIT
#
# Portions of this file are adapted from “barviz / barviz-mod”
#   Copyright (c) 2022 Jean-Luc Parouty
#   Licensed under the MIT License (see LICENSES/LICENSE-MIT-barviz-mod)
#
# Additional modifications:
#   Copyright (c) 2025, Jean-Pierre Morard, THALES SIX GTS FRANCE SAS
#   Licensed under the BSD 3-Clause License (see LICENSE)
#
# BSD 3-Clause License
#
# Copyright (c) 2025, Jean-Pierre Morard, THALES SIX GTS FRANCE SAS
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice, this list of conditions and the following disclaimer.
# 2. Redistributions in binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the documentation and/or other materials provided with the distribution.
# 3. Neither the name of Jean-Pierre Morard nor the names of its contributors, or THALES SIX GTS FRANCE SAS, may be used to endorse or promote products derived from this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

import sys
import logging
import numpy as np
from pathlib import Path
import pandas as pd
from agi_pages.barycentric import plot_projection
from agi_web import python_ui as st
from sklearn.preprocessing import StandardScaler
from scipy.signal import savgol_filter
from agi_pages.runtime import ensure_repo_on_path, resolve_active_app_path

ensure_repo_on_path(__file__)

from agi_pages.runtime import (
    configure_streamlit_page,
    render_streamlit_page_header,
    reset_scoped_session_state,
)
from agi_env import AgiEnv
from agi_env.app_settings_support import read_app_settings, update_app_settings_owned
from agi_gui.pagelib import find_files, load_df, JumpToMain, update_datadir, _dump_toml_payload

logger = logging.getLogger(__name__)

var = ["discrete", "continuous", "lat", "long"]
var_default = [0, None]

configure_streamlit_page(st, title="Barycentric Graph")
render_streamlit_page_header(st, title=":chart_with_upwards_trend: Barycentric Graph", show_logo=False)


PAGE_KEY_PREFIX = "view_barycentric"
APP_SCOPE_KEY = f"{PAGE_KEY_PREFIX}:active_app_scope"
APP_SCOPED_SESSION_KEY_PREFIXES = (f"{PAGE_KEY_PREFIX}:",)
APP_SCOPED_SESSION_DEFAULT_KEYS = (
    "env",
    "IS_SOURCE_ENV",
    "IS_WORKER_ENV",
    "apps_path",
    "app",
    "project",
    "projects",
    "TABLE_MAX_ROWS",
    "GUI_SAMPLING",
    "datadir",
    "input_datadir",
    "csv_files",
    "df_file",
    "loaded_df",
    "variables",
    "df_cols",
    "coltype",
    "discrete",
    "continuous",
    "lat",
    "long",
)


def _vb_key(name: str) -> str:
    return f"{PAGE_KEY_PREFIX}:{name}"


INPUT_DATADIR_KEY = _vb_key("input_datadir")
DF_FILE_KEY = _vb_key("df_file")


def _ensure_choice_state(key: str, options: list, default):
    if not options:
        return None
    if st.session_state.get(key) not in options:
        st.session_state[key] = default if default in options else options[0]
    return st.session_state[key]


def _reset_app_scoped_session_state(active_app: Path) -> bool:
    """Clear Barycentric page state that belongs to a specific active app."""

    return reset_scoped_session_state(
        st.session_state,
        APP_SCOPE_KEY,
        active_app,
        keys=APP_SCOPED_SESSION_DEFAULT_KEYS,
        prefixes=APP_SCOPED_SESSION_KEY_PREFIXES,
    )


def __normalize_data(data):
    """
    Normalize the input data using StandardScaler.

    Args:
        data (DataFrame): Input data to be normalized.

    Returns:
        DataFrame: Normalized data using StandardScaler.

    Raises:
        None
    """    
    scaler = StandardScaler()
    data = data.fillna(0)
    normalized_data = pd.DataFrame(scaler.fit_transform(data), columns=data.columns)
    return normalized_data


def _maybe_smooth_long_column(df: pd.DataFrame) -> None:
    """
    Apply a Savitzky-Golay filter to the 'long' column when sufficient data exists.
    """
    if "long" not in df.columns:
        return

    long_numeric = pd.to_numeric(df["long"], errors="coerce")
    valid_mask = long_numeric.notna()
    valid_count = int(valid_mask.sum())
    if valid_count < 5:
        return

    # Choose an odd window length no larger than 21 and not exceeding valid_count
    window_length = min(21, valid_count if valid_count % 2 else valid_count - 1)

    polyorder = 2 if window_length > 3 else 1

    try:
        smoothed_values = savgol_filter(long_numeric[valid_mask], window_length=window_length, polyorder=polyorder)
    except ValueError:
        # Fall back to no smoothing if the parameters are incompatible
        return

    df.loc[valid_mask, "long"] = smoothed_values


def __bary_visualisation(df, selected_format, selected_name, selected_x1, selected_x2, color=None):
    """
    Visualize barycentric coordinates using a simplex plot.

    Args:
        df (DataFrame): The input DataFrame with the data to visualize.
        selected_format (str): The selected format for visualization.
        selected_name (str): The selected name for visualization.
        selected_x1 (str): The selected x-axis parameter for visualization.
        selected_x2 (str): The selected y-axis parameter for visualization.
        color (str): Optional parameter for color coding.

    Returns:
        None

    Raises:
        JumpToMain: If an exception occurs while trying to update the visualization.

    Notes:
        This function visualizes barycentric coordinates using a simplex plot, with optional color coding based on a specified parameter.
        The input DataFrame should contain the data to be visualized.
    """    
    normalized_data = __normalize_data(df)
    numpy_array = normalized_data.values
    barycentric_data = np.exp(numpy_array) / np.sum(
        np.exp(numpy_array), axis=1, keepdims=True
    )
    barycentric_data = pd.DataFrame(barycentric_data, columns=df.columns)

    color_df = None
    if color is not None:
        color_df = st.session_state.loaded_df[color].reindex(df.index)
        labels = [
            f"Index: {index} | "
            + " | ".join(
                f"{selected_x2}: {col} | {selected_x1}: {val}"
                for col, val in row.items() if pd.notna(val)
            )
            + f" | {color}: {value}"
            for (index, row), value in zip(df.iterrows(), color_df)
        ]
    else:
        labels = [
            (
                f"Index: {index} | {' | '.join(f'{col}: {val}' for col, val in row.items())}"
            )
            for index, row in df.iterrows()
        ]
    st.header(f"{selected_x1} per {selected_x2}")
    plot_projection(st, barycentric_data, labels, color_df, selected_name, selected_format)

    try:
        st.write(st.session_state.loaded_df[[f"{selected_x2}", f"{selected_x1}"]].T)
    except Exception as e:
        JumpToMain(e)

    tables = [f"Normalized {selected_x1}", "Barycentric coordinates"]
    selected_table = st.selectbox(
        label="Data",
        label_visibility="hidden",
        options=tables,
        key=_vb_key("barycentric_table"),
    )
    if selected_table == tables[0]:
        st.write(normalized_data)
    else:
        st.write(barycentric_data)


def page(env):
    # Initialize session state
    """
    Page function for displaying data visualization tools.

    This function sets up the data directory, project, and visualization parameters for the user interface.

    Returns:
        None

    Raises:
        None
    """

    if "project" not in st.session_state:
        st.session_state["project"] = env.target

    if "projects" not in st.session_state:
        st.session_state["projects"] = env.projects

    # Load persisted settings
    settings_path = Path(env.app_settings_file)
    persisted = {}
    try:
        persisted = read_app_settings(settings_path)
    except Exception:
        persisted = {}
    raw_view_settings = persisted.get("view_barycentric", {}) if isinstance(persisted, dict) else {}
    view_settings = raw_view_settings if isinstance(raw_view_settings, dict) else {}

    # Seed session from persisted values
    if "datadir" not in st.session_state and "datadir" in view_settings:
        st.session_state["datadir"] = view_settings["datadir"]
    if DF_FILE_KEY not in st.session_state and "df_file" in view_settings:
        st.session_state[DF_FILE_KEY] = view_settings["df_file"]

    datadir = Path(st.session_state.datadir)
    # Data directory input
    st.sidebar.text_input(
        "Data Directory",
        value=str(st.session_state.datadir),
        key=INPUT_DATADIR_KEY,
        on_change=update_datadir,
        args=("datadir", INPUT_DATADIR_KEY),
    )

    if not datadir.exists() or not datadir.is_dir():
        st.sidebar.error("Directory not found.")
        st.warning("A valid data directory is required to proceed.")
        return  # Stop further processing

    # Find CSV files in the data directory
    files = find_files(st.session_state["datadir"])
    visible = []
    for f in files:
        try:
            parts = f.relative_to(datadir).parts
        except Exception:
            parts = f.parts
        if any(part.startswith(".") for part in parts):
            continue
        visible.append(f)
    st.session_state["csv_files"] = visible
    if not st.session_state["csv_files"]:
        st.warning("A dataset is required to proceed. Please added via memu execute/export.")
        st.stop()  # Stop further processing

    # Prepare list of CSV files relative to the data directory
    csv_files_rel = []
    for file in st.session_state["csv_files"]:
        try:
            csv_files_rel.append(Path(file).relative_to(datadir).as_posix())
        except (TypeError, ValueError):
            continue
    csv_files_rel = sorted(csv_files_rel)
    settings_file = st.session_state.get(DF_FILE_KEY)
    if settings_file not in csv_files_rel:
        st.session_state[DF_FILE_KEY] = csv_files_rel[0]

    # DataFrame selection
    st.sidebar.selectbox(
        label="DataFrame",
        options=csv_files_rel,
        key=DF_FILE_KEY,
    )

    # Check if a DataFrame has been selected
    if not st.session_state.get(DF_FILE_KEY):
        st.warning("Please select a dataset to proceed.")
        return  # Stop further processing

    # Load the selected DataFrame
    df_file_abs = Path(st.session_state.datadir) / st.session_state[DF_FILE_KEY]
    cache_buster = None
    try:
        cache_buster = df_file_abs.stat().st_mtime_ns
    except OSError:
        logger.debug("Unable to stat %s for dataframe cache busting", df_file_abs, exc_info=True)
    try:
        st.session_state["loaded_df"] = load_df(df_file_abs, with_index=True, cache_buster=cache_buster)
    except Exception as e:
        st.error(f"Error loading data: {e}")
        st.warning("The selected data file could not be loaded. Please select a valid file.")
        return  # Stop further processing

    # Check if data is loaded and valid
    if (
            "loaded_df" not in st.session_state
            or not isinstance(st.session_state.loaded_df, pd.DataFrame)
            or not st.session_state.loaded_df.shape[1] > 0
    ):
        st.warning("The dataset is empty or could not be loaded. Please select a valid data file.")
        return  # Stop further processing

    # Persist selections
    save_fields = {
        "datadir": str(st.session_state.get("datadir", "")),
        "df_file": st.session_state.get(DF_FILE_KEY, ""),
    }
    changed_keys: list[str] = []
    for k, v in save_fields.items():
        if view_settings.get(k) != v and v not in (None, ""):
            view_settings[k] = v
            changed_keys.append(k)
    if changed_keys:
        persisted["view_barycentric"] = view_settings
        try:
            persisted, _ = update_app_settings_owned(
                settings_path,
                persisted,
                owned_paths=tuple(
                    ("view_barycentric", key) for key in changed_keys
                ),
                dump_fn=_dump_toml_payload,
            )
        except Exception:
            logger.warning("Unable to persist view_barycentric settings to %s", settings_path, exc_info=True)


    if DF_FILE_KEY in st.session_state and st.session_state[DF_FILE_KEY]:
        df_file_abs = Path(st.session_state.datadir) / st.session_state[DF_FILE_KEY]
        cache_buster = None
        try:
            cache_buster = df_file_abs.stat().st_mtime_ns
        except OSError:
            logger.debug("Unable to stat %s for dataframe cache busting", df_file_abs, exc_info=True)
        st.session_state["loaded_df"] = load_df(df_file_abs, cache_buster=cache_buster)

    if "loaded_df" in st.session_state:
        if (
                isinstance(st.session_state.loaded_df, pd.DataFrame)
                and not st.session_state.loaded_df.empty
        ):
            nrows = st.session_state.loaded_df.shape[0]
            row_limit_key = _vb_key("row_limit")
            default_lines = min(max(10, nrows // 10), nrows)
            try:
                current_lines = int(st.session_state.get(row_limit_key, default_lines))
            except Exception:
                current_lines = default_lines
            st.session_state[row_limit_key] = min(max(10, current_lines), nrows)
            lines = st.slider(
                "Number of rows:",
                min_value=10,
                max_value=nrows,
                key=row_limit_key,
                step=100,
            )
            if lines >= 0:
                st.session_state.loaded_df = st.session_state.loaded_df.iloc[:lines, :]

            _maybe_smooth_long_column(st.session_state.loaded_df)

            if "project" in st.session_state:
                st.markdown(f"{env.target} worker arguments:")
                settings = read_app_settings(env.app_settings_file)
                current_filename = Path(__file__).stem
                # set default values
                if (
                    current_filename in settings
                    and isinstance(settings[current_filename], dict)
                    and "variables" in settings[current_filename]
                ):
                    st.session_state["variables"] = settings[current_filename][
                        "variables"
                    ]

                # Get the list of column names from the loaded DataFrame.
                st.session_state.df_cols = st.session_state.loaded_df.columns.tolist()

                numeric_cols = []
                for col in st.session_state.df_cols:
                    try:
                        # Use the DataFrame (loaded_df) to access the column.
                        st.session_state.loaded_df[col].astype(float)
                        numeric_cols.append(col)
                    except Exception:
                        # If conversion fails, skip the column.
                        pass

                # st.write("Columns that can be converted to float:", numeric_cols)

                if "variables" in st.session_state:
                    default_x1 = st.session_state.variables[0]
                    default_x2 = st.session_state.variables[1]
                    default_color = st.session_state.variables[2]
                else:
                    default_x1 = st.session_state.df_cols[0]
                    default_x2 = st.session_state.df_cols[0]
                    default_color = st.session_state.df_cols[0]

                col1, col2, col3 = st.columns(3)

                with col1:
                    x1_key = _vb_key("selected_x1")
                    _ensure_choice_state(x1_key, numeric_cols, default_x1)
                    selected_x1 = st.selectbox(
                        "Correlated variables pair",
                        numeric_cols,
                        key=x1_key,
                    )
                    x2_key = _vb_key("selected_x2")
                    _ensure_choice_state(x2_key, numeric_cols, default_x2)
                    selected_x2 = st.selectbox(
                        "Correlated variables",
                        numeric_cols,
                        label_visibility="collapsed",
                        key=x2_key,
                    )
                with col2:
                    color_key = _vb_key("selected_color")
                    _ensure_choice_state(color_key, st.session_state.df_cols, default_color)
                    selected_color = st.selectbox(
                        "Color",
                        st.session_state.df_cols,
                        key=color_key,
                    )
                with col3:
                    figure_name_key = _vb_key("figure_name")
                    st.session_state.setdefault(figure_name_key, "myfigure")
                    selected_name = st.text_input(label="File", key=figure_name_key)
                    format_key = _vb_key("figure_format")
                    _ensure_choice_state(format_key, ["jpeg", "png", "svg", "webp"], "jpeg")
                    selected_format = st.selectbox(
                        label="Format",
                        label_visibility="collapsed",
                        options=["jpeg", "png", "svg", "webp"],
                        key=format_key,
                    )

                if selected_x1 and selected_x2 and selected_color:
                    pivot_df = st.session_state.loaded_df.drop_duplicates(
                        subset=[selected_x1]
                    )
                    pivot_df = pivot_df.dropna(subset=[selected_x1, selected_x2])
                    pivot_df = pivot_df.pivot(columns=selected_x1, values=selected_x2)

                    if pivot_df.shape[1] > 1:
                        __bary_visualisation(pivot_df,
                                             selected_format,
                                             selected_name,
                                             selected_x1,
                                             selected_x2,
                                             color=selected_color)
                    else:
                        st.info(
                            f"Error: only 1 distinct value for {selected_x2}. To plot this graph, there must be at "
                            f"least 2 different values for {selected_x2} in the provided dataset."
                            f"Select more rows, or choose another correlated variable."
                        )


# -------------------- Main Application Entry -------------------- #
def main():
    """
    Main function to run the application.
    """
    try:
        active_app = resolve_active_app_path(
            error_fn=st.error,
            stop_fn=lambda: st.stop(),
            not_found_stop_fn=lambda: sys.exit(1),
            missing_message="Error: missing --active-app argument.",
            not_found_message="Error: provided --active-app path not found: {path}",
        )

        _reset_app_scoped_session_state(active_app)
        if "coltype" not in st.session_state:
            st.session_state["coltype"] = var[0]

        # Short app name (e.g., 'flight_telemetry_project')
        app = active_app.name
        st.session_state["apps_path"] = str(active_app.parent)
        st.session_state["app"] = app

        env = AgiEnv.session_for_app(
            apps_path=active_app.parent,
            app=app,
            verbose=1,
        )
        env.init_done = True
        st.session_state['env'] = env
        st.session_state["IS_SOURCE_ENV"] = env.is_source_env
        st.session_state["IS_WORKER_ENV"] = env.is_worker_env

        if "TABLE_MAX_ROWS" not in st.session_state:
            st.session_state["TABLE_MAX_ROWS"] = env.TABLE_MAX_ROWS
        if "GUI_SAMPLING" not in st.session_state:
            st.session_state["GUI_SAMPLING"] = env.GUI_SAMPLING

        # Initialize session state
        page(env)

    except Exception as e:
        st.error(f"An error occurred: {e}")
        import traceback

        st.caption("Full traceback")
        st.code(traceback.format_exc(), language="text", height=400)


# -------------------- Main Entry Point -------------------- #
if __name__ == "__main__":
    main()
