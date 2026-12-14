from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest


MODULE_PATH = Path("src/agilab/apps-pages/view_barycentric/src/view_barycentric/view_barycentric.py")
FAKE_DEP_MODULES = (
    "scipy",
    "scipy.signal",
    "sklearn",
    "sklearn.preprocessing",
)

class _State(dict):
    def __getattr__(self, item):
        try:
            return self[item]
        except KeyError as exc:
            raise AttributeError(item) from exc

    def __setattr__(self, item, value):
        self[item] = value


@pytest.fixture(autouse=True)
def _restore_page_dependency_modules():
    sentinel = object()
    original_modules = {name: sys.modules.get(name, sentinel) for name in FAKE_DEP_MODULES}
    yield
    for name, original in original_modules.items():
        if original is sentinel:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


def _load_module():
    # Load Streamlit/Plotly before installing fake scientific dependencies so
    # their global module state is initialized against the real environment.
    from agi_web import python_ui as streamlit  # noqa: F401


    fake_sklearn = ModuleType("sklearn")
    fake_preprocessing = ModuleType("sklearn.preprocessing")
    fake_scipy = ModuleType("scipy")
    fake_signal = ModuleType("scipy.signal")

    class _StandardScaler:
        def fit_transform(self, data):
            return data

    fake_preprocessing.StandardScaler = _StandardScaler
    fake_sklearn.preprocessing = fake_preprocessing
    fake_signal.savgol_filter = lambda values, window_length, polyorder: values
    fake_scipy.signal = fake_signal

    spec = importlib.util.spec_from_file_location("view_barycentric_test_module", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.dict(
        sys.modules,
        {
            "sklearn": fake_sklearn,
            "sklearn.preprocessing": fake_preprocessing,
            "scipy": fake_scipy,
            "scipy.signal": fake_signal,
        },
    ):
        spec.loader.exec_module(module)
    return module


def _seed_fake_page_deps(monkeypatch, tmp_path: Path) -> None:
    fake_root = tmp_path / "fake_page_deps"
    sklearn_pkg = fake_root / "sklearn"
    scipy_pkg = fake_root / "scipy"
    sklearn_pkg.mkdir(parents=True, exist_ok=True)
    scipy_pkg.mkdir(parents=True, exist_ok=True)
    (sklearn_pkg / "__init__.py").write_text("", encoding="utf-8")
    (sklearn_pkg / "preprocessing.py").write_text(
        "class StandardScaler:\n"
        "    def fit_transform(self, data):\n"
        "        return data\n",
        encoding="utf-8",
    )
    (scipy_pkg / "__init__.py").write_text("", encoding="utf-8")
    (scipy_pkg / "signal.py").write_text(
        "def savgol_filter(values, window_length, polyorder):\n"
        "    return values\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(fake_root))


def test_maybe_smooth_long_column_skips_small_series() -> None:
    module = _load_module()
    df = pd.DataFrame({"long": [1.0, 2.0, 3.0, 4.0]})

    module._maybe_smooth_long_column(df)

    assert df["long"].tolist() == [1.0, 2.0, 3.0, 4.0]


def test_maybe_smooth_long_column_updates_valid_values(monkeypatch) -> None:
    module = _load_module()
    df = pd.DataFrame({"long": [1.0, 2.0, 3.0, 4.0, 5.0, None]})

    def fake_filter(values, window_length, polyorder):
        assert window_length == 5
        assert polyorder == 2
        return [42.0] * len(values)

    monkeypatch.setattr(module, "savgol_filter", fake_filter)

    module._maybe_smooth_long_column(df)

    assert df["long"].tolist()[:5] == [42.0, 42.0, 42.0, 42.0, 42.0]
    assert pd.isna(df["long"].iloc[5])


def test_maybe_smooth_long_column_handles_missing_column_and_filter_errors(monkeypatch) -> None:
    module = _load_module()
    no_long = pd.DataFrame({"lat": [1.0, 2.0, 3.0]})
    module._maybe_smooth_long_column(no_long)
    assert list(no_long.columns) == ["lat"]

    df = pd.DataFrame({"long": [1.0, 2.0, 3.0, 4.0, 5.0]})
    monkeypatch.setattr(
        module,
        "savgol_filter",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("bad window")),
    )
    module._maybe_smooth_long_column(df)
    assert df["long"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_normalize_data_fills_missing_values() -> None:
    module = _load_module()
    df = pd.DataFrame({"x": [1.0, None], "y": [2.0, 4.0]})

    normalized = module.__normalize_data(df)

    assert normalized.equals(pd.DataFrame({"x": [1.0, 0.0], "y": [2.0, 4.0]}))


def test_projection_geometry_and_export():
    from agi_pages.barycentric import plot_projection, simplex_vertices

    points = simplex_vertices(4)
    assert points.shape == (4, 3)
    np.testing.assert_allclose(np.linalg.norm(points, axis=1), 1)
    assert points[0, 1] == 1 and points[-1, 1] == -1
    charts = []
    ui = SimpleNamespace(plotly_chart=lambda fig, config: charts.append((fig, config)))
    weights = pd.DataFrame([[1, 0, 0, 0], [.25] * 4], columns=list("abcd"))
    plot_projection(ui, weights, ["first", "mean"], None, "demo", "svg")
    fig, config = charts[0]
    assert list(fig.data[0].text) == list("abcd")
    scatter = fig.data[1]
    assert list(scatter.text) == ["first", "mean"]
    np.testing.assert_allclose(np.column_stack((scatter.x, scatter.y, scatter.z)),
                               [points[0], points.mean(axis=0)], atol=1e-14)
    assert config["toImageButtonOptions"]["format"] == "svg"
    assert config["toImageButtonOptions"]["filename"] == "demo"


def test_bary_visualisation_supports_colored_and_plain_modes(monkeypatch) -> None:
    module = _load_module()

    plotted = {}

    def capture(fig, config):
        plotted["format"] = config["toImageButtonOptions"]["format"]
        plotted["marker"] = fig.data[1].marker

    writes: list[object] = []
    headers: list[str] = []
    state = _State(
        loaded_df=pd.DataFrame(
            {
                "slot": [1, 2],
                "value": [3.0, 4.0],
                "numeric_color": [10.0, 20.0],
            }
        )
    )
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=state,
            header=headers.append,
            plotly_chart=capture,
            write=lambda value: writes.append(value),
            selectbox=lambda label, label_visibility=None, options=None, **kwargs: options[0],
        ),
    )

    bary_df = pd.DataFrame({"alpha": [1.0, 2.0], "beta": [3.0, 4.0]})
    module.__bary_visualisation(
        bary_df,
        selected_format="png",
        selected_name="demo",
        selected_x1="slot",
        selected_x2="value",
        color="numeric_color",
    )

    assert headers == ["slot per value"]
    assert plotted["format"] == "png"
    assert list(plotted["marker"].color) == [10, 20]
    assert isinstance(writes[0], pd.DataFrame)
    assert isinstance(writes[-1], pd.DataFrame)

    writes.clear()
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=state,
            header=headers.append,
            plotly_chart=capture,
            write=lambda value: writes.append(value),
            selectbox=lambda label, label_visibility=None, options=None, **kwargs: options[1],
        ),
    )

    module.__bary_visualisation(
        bary_df,
        selected_format="svg",
        selected_name="demo",
        selected_x1="slot",
        selected_x2="value",
        color=None,
    )

    assert plotted["format"] == "svg"
    assert plotted["marker"].color == "blue"
    barycentric_table = writes[-1]
    assert np.allclose(barycentric_table.sum(axis=1).to_numpy(), np.ones(len(barycentric_table)))


def test_bary_visualisation_handles_categorical_colors_and_jump(monkeypatch) -> None:
    module = _load_module()

    class _Jump(RuntimeError):
        pass

    session_state = _State(
        loaded_df=pd.DataFrame(
            {
                "slot": [1, 2],
                "value": [3.0, 4.0],
                "color_name": ["blue", "red"],
            }
        )
    )

    monkeypatch.setattr(module, "JumpToMain", lambda exc: (_ for _ in ()).throw(_Jump(str(exc))))

    def fail_write(_value):
        raise ValueError("write failed")

    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            header=lambda *_args, **_kwargs: None,
            write=fail_write,
            plotly_chart=lambda fig, config: None,
            selectbox=lambda label, label_visibility=None, options=None, **kwargs: options[0],
        ),
    )

    with pytest.raises(_Jump):
        module.__bary_visualisation(
            pd.DataFrame({"alpha": [1.0, 2.0], "beta": [3.0, 4.0]}),
            selected_format="png",
            selected_name="demo",
            selected_x1="slot",
            selected_x2="value",
            color="color_name",
        )


def test_page_handles_load_failure(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    data_file.write_text("a,b\n1,2\n", encoding="utf-8")
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text("", encoding="utf-8")

    errors: list[str] = []
    warnings: list[str] = []
    session_state = _State({"datadir": str(datadir), module.DF_FILE_KEY: "dataset.csv"})
    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: None,
        error=errors.append,
    )
    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("boom")))
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=warnings.append,
            error=errors.append,
        ),
    )

    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)

    assert any("Error loading data: boom" in message for message in errors)
    assert any("could not be loaded" in message for message in warnings)


def test_view_barycentric_warns_when_data_dir_missing(
    tmp_path: Path, monkeypatch, create_temp_app_project, run_page_app_test
) -> None:
    _seed_fake_page_deps(monkeypatch, tmp_path)
    missing_data_dir = tmp_path / "missing-data"
    project_dir = create_temp_app_project(
        "demo_bary_project",
        "demo_bary",
        f"[view_barycentric]\n" f'datadir = "{missing_data_dir.as_posix()}"\n',
        pyproject_name="demo-bary-project",
    )

    at = run_page_app_test(str(MODULE_PATH), project_dir, timeout=60)

    assert not at.exception
    assert any("Barycentric Graph" in title.value for title in at.title)
    assert any("A valid data directory is required to proceed." in warning.value for warning in at.warning)


def test_page_with_single_distinct_axis_shows_info(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "bary-data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    data_file.write_text("constant_axis,value_axis,color_axis\n", encoding="utf-8")
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text(
        "[view_barycentric]\n"
        "variables = ['constant_axis', 'value_axis', 'color_axis']\n",
        encoding="utf-8",
    )

    dataset = pd.DataFrame(
        {
            "constant_axis": [1] * 100,
            "value_axis": np.arange(100),
            "color_axis": np.arange(100),
        }
    )
    infos: list[str] = []

    class _ColumnContext:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    session_state = _State({"datadir": str(datadir), module.DF_FILE_KEY: "dataset.csv"})
    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: session_state[module.DF_FILE_KEY],
        error=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: dataset.copy())
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
            slider=lambda *args, **kwargs: 10,
            markdown=lambda *args, **kwargs: None,
            columns=lambda n: [_ColumnContext() for _ in range(n)],
            selectbox=lambda label, options, **kwargs: {
                "Correlated variables pair": "constant_axis",
                "Correlated variables": "value_axis",
                "Color": "color_axis",
                "Format": "png",
            }.get(label, options[0] if options else None),
            text_input=lambda *args, **kwargs: "figure",
            info=infos.append,
        ),
    )

    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)

    assert any("only 1 distinct value" in message for message in infos)


def test_page_warns_when_no_files(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text("", encoding="utf-8")
    warnings: list[str] = []

    class _StopCalled(RuntimeError):
        pass

    df_select_calls = []

    def sidebar_selectbox(*args, **kwargs):
        df_select_calls.append((args, kwargs))
        return None

    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=sidebar_selectbox,
        error=lambda *args, **kwargs: None,
    )

    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=_State(datadir=str(datadir)),
            sidebar=sidebar,
            warning=warnings.append,
            error=lambda *args, **kwargs: None,
            stop=lambda: (_ for _ in ()).throw(_StopCalled()),
        ),
    )
    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    with pytest.raises(_StopCalled):
        module.page(env)
    assert any("dataset is required" in message.lower() for message in warnings)


def test_page_warns_when_loaded_df_invalid(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    data_file.write_text("a,b\n1,2\n", encoding="utf-8")
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text("", encoding="utf-8")
    warnings: list[str] = []

    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: None,
        error=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: pd.DataFrame())
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=_State(datadir=str(datadir), df_file="dataset.csv"),
            sidebar=sidebar,
            warning=warnings.append,
            error=lambda *args, **kwargs: None,
        ),
    )
    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)
    assert any("dataset is empty" in message.lower() for message in warnings)


def test_view_barycentric_page_seeds_df_file_from_persisted_settings(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    data_file.write_text("axis_a,axis_b,color_axis\n0,1,blue\n1,2,blue\n", encoding="utf-8")
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text(
        "[view_barycentric]\n"
        f'datadir = "{datadir.as_posix()}"\n'
        'df_file = "dataset.csv"\n',
        encoding="utf-8",
    )

    dataset = pd.DataFrame(
        {
            "axis_a": list(range(10)),
            "axis_b": list(range(10, 20)),
            "color_axis": ["blue"] * 10,
        }
    )

    class _ColumnContext:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    session_state = _State()
    df_select_calls = []

    def sidebar_selectbox(*args, **kwargs):
        df_select_calls.append((args, kwargs))
        return None

    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=sidebar_selectbox,
        error=lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: dataset.copy())
    monkeypatch.setattr(module, "__bary_visualisation", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
            slider=lambda *args, **kwargs: 10,
            markdown=lambda *args, **kwargs: None,
            columns=lambda n: [_ColumnContext() for _ in range(n)],
            selectbox=lambda label, options, **kwargs: {
                "Correlated variables pair": "axis_a",
                "Correlated variables": "axis_b",
                "Color": "color_axis",
                "Format": "png",
            }.get(label, options[0] if options else None),
            text_input=lambda *args, **kwargs: "figure",
            info=lambda *args, **kwargs: None,
        ),
    )

    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)
    assert session_state[module.DF_FILE_KEY] == "dataset.csv"
    assert df_select_calls
    _, df_select_kwargs = df_select_calls[0]
    assert df_select_kwargs["key"] == module.DF_FILE_KEY
    assert "index" not in df_select_kwargs
    assert "args" not in df_select_kwargs

    assert session_state["datadir"] == str(datadir)
    assert session_state[module.DF_FILE_KEY] == "dataset.csv"


def test_view_barycentric_main_reports_missing_app_and_page_errors(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    errors: list[str] = []

    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=_State(),
            error=errors.append,
            caption=lambda _message: None,
            code=lambda _message, **_kwargs: None,
        ),
    )
    monkeypatch.setattr(module.sys, "argv", ["view_barycentric.py", "--active-app", str(tmp_path / "missing_app")])
    with pytest.raises(SystemExit):
        module.main()
    assert any("provided --active-app path not found" in message.lower() for message in errors)

    errors.clear()
    active_app = tmp_path / "apps" / "demo_project"
    active_app.mkdir(parents=True)

    class FakeEnv:
        def __init__(self, apps_path, app, verbose):
            self.apps_path = apps_path
            self.app = app
            self.verbose = verbose
            self.TABLE_MAX_ROWS = 10
            self.GUI_SAMPLING = 1
            self.is_source_env = True
            self.is_worker_env = False

        @classmethod
        def session_for_app(cls, *, apps_path, app, verbose):
            return cls(apps_path, app, verbose)

    monkeypatch.setattr(module, "AgiEnv", FakeEnv)
    monkeypatch.setattr(module, "page", lambda env: (_ for _ in ()).throw(RuntimeError("page boom")))
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=_State(),
            error=errors.append,
            caption=lambda _message: None,
            code=lambda _message, **_kwargs: None,
        ),
    )
    monkeypatch.setattr(module.sys, "argv", ["view_barycentric.py", "--active-app", str(active_app)])
    module.main()
    assert any("page boom" in message for message in errors)


def test_view_barycentric_resets_app_scoped_state_on_active_app_change(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    first_app = tmp_path / "first_app"
    second_app = tmp_path / "second_app"
    first_app.mkdir()
    second_app.mkdir()
    session_state = _State(
        {
            module.APP_SCOPE_KEY: str(first_app.resolve()),
            "env": object(),
            "datadir": "/tmp/old-data",
            "csv_files": ["old.csv"],
            "df_file": "old.csv",
            "loaded_df": object(),
            "variables": ["old-x", "old-y", "old-color"],
            "view_barycentric:future_widget": "old",
            "unrelated": "keep",
        }
    )
    monkeypatch.setattr(module, "st", SimpleNamespace(session_state=session_state))

    assert module._reset_app_scoped_session_state(first_app) is False
    assert "datadir" in session_state

    assert module._reset_app_scoped_session_state(second_app) is True
    assert session_state[module.APP_SCOPE_KEY] == str(second_app.resolve())
    assert session_state["unrelated"] == "keep"
    for key in (
        "env",
        "datadir",
        "csv_files",
        "df_file",
        "loaded_df",
        "variables",
        "view_barycentric:future_widget",
    ):
        assert key not in session_state


def test_view_barycentric_repo_path_and_visible_file_helpers(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    repo_root = tmp_path / "repo"
    src_root = repo_root / "src"
    app_root = src_root / "agilab" / "apps-pages" / "view_barycentric" / "src" / "view_barycentric"
    app_root.mkdir(parents=True)
    module_path = app_root / "view_barycentric.py"
    module_path.write_text("# stub\n", encoding="utf-8")

    # ensure_repo_on_path also extends the imported package's search path.
    package = sys.modules.get("agilab")
    if package is not None and hasattr(package, "__path__"):
        monkeypatch.setattr(package, "__path__", list(package.__path__))
    monkeypatch.setattr(module, "__file__", str(module_path))
    monkeypatch.setattr(module.sys, "path", [])
    module.ensure_repo_on_path(module.__file__)

    assert str(src_root) in module.sys.path
    assert str(repo_root) in module.sys.path

    datadir = tmp_path / "data"
    datadir.mkdir()
    visible = datadir / "visible.csv"
    hidden = datadir / ".shadow" / "hidden.csv"
    outside = tmp_path / "outside.csv"
    visible.write_text("a,b\n1,2\n", encoding="utf-8")

    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text("[broken", encoding="utf-8")
    warnings: list[str] = []
    session_state = _State(datadir=str(datadir), df_file="outside.csv")
    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: None,
        error=lambda *args, **kwargs: None,
    )

    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [visible, hidden, outside])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: pd.DataFrame())
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=warnings.append,
            error=lambda *args, **kwargs: None,
        ),
    )
    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)

    assert session_state["csv_files"] == [visible, outside]
    assert any("dataset is empty" in message.lower() for message in warnings)


@pytest.mark.parametrize("raw_count", [None, "invalid", -5, 999])
def test_view_barycentric_page_persists_and_calls_visualisation(monkeypatch, tmp_path: Path, raw_count) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text("", encoding="utf-8")
    saved_payloads: list[dict] = []
    visualisation_calls: list[tuple[pd.DataFrame, str, str, str, str, str]] = []

    dataset = pd.DataFrame(
        {
            "axis_a": [0, 0, 1, 1, 2, 2, 3, 3, 4, 4],
            "axis_b": [10, 11, 12, 13, 14, 15, 16, 17, 18, 19],
            "color_axis": ["blue"] * 10,
            "textual": ["x"] * 10,
        }
    )

    class _ColumnContext:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    session_state = _State({"datadir": str(datadir), module.DF_FILE_KEY: "dataset.csv"})
    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: session_state[module.DF_FILE_KEY],
        error=lambda *args, **kwargs: None,
    )

    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(module, "load_df", lambda *_args, **_kwargs: dataset.copy())
    monkeypatch.setattr(module, "_maybe_smooth_long_column", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        module,
        "__bary_visualisation",
        lambda df, selected_format, selected_name, selected_x1, selected_x2, color=None: visualisation_calls.append(
            (df.copy(), selected_format, selected_name, selected_x1, selected_x2, color)
        ),
    )
    monkeypatch.setattr(
        module,
        "_dump_toml_payload",
        lambda payload, fh: (saved_payloads.append(payload), fh.write(b"[view_barycentric]\n")),
    )
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
            slider=lambda *args, **kwargs: 10,
            markdown=lambda *args, **kwargs: None,
            columns=lambda n: [_ColumnContext() for _ in range(n)],
            selectbox=lambda label, options, **kwargs: {
                "Correlated variables pair": "axis_a",
                "Correlated variables": "axis_b",
                "Color": "color_axis",
                "Format": "png",
            }.get(label, options[0] if options else None),
            text_input=lambda *args, **kwargs: "figure",
            info=lambda *args, **kwargs: None,
        ),
    )

    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    session_state[module._vb_key("row_limit")] = raw_count
    module.page(env)
    assert session_state[module._vb_key("row_limit")] == len(dataset)

    assert visualisation_calls
    pivot_df, selected_format, selected_name, selected_x1, selected_x2, color = visualisation_calls[0]
    assert selected_format == "png"
    assert selected_name == "figure"
    assert (selected_x1, selected_x2, color) == ("axis_a", "axis_b", "color_axis")
    assert pivot_df.shape[1] > 1
    assert saved_payloads and saved_payloads[0]["view_barycentric"]["df_file"] == "dataset.csv"


def test_view_barycentric_page_seeds_persisted_df_file_and_tolerates_write_failures(monkeypatch, tmp_path: Path) -> None:
    module = _load_module()
    datadir = tmp_path / "data"
    datadir.mkdir()
    data_file = datadir / "dataset.csv"
    data_file.write_text("axis_a,axis_b,color_axis\n1,2,blue\n2,3,blue\n3,4,blue\n4,5,blue\n5,6,blue\n", encoding="utf-8")
    settings_path = tmp_path / "app_settings.toml"
    settings_path.write_text(
        "[view_barycentric]\n"
        f'datadir = "{datadir.as_posix()}"\n'
        'df_file = "dataset.csv"\n',
        encoding="utf-8",
    )

    class _ColumnContext:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    session_state = _State({"datadir": str(datadir), module.DF_FILE_KEY: "dataset.csv"})
    sidebar = SimpleNamespace(
        text_input=lambda *args, **kwargs: None,
        selectbox=lambda *args, **kwargs: session_state.get(module.DF_FILE_KEY, "dataset.csv"),
        error=lambda *args, **kwargs: None,
    )

    monkeypatch.setattr(module, "find_files", lambda *_args, **_kwargs: [data_file])
    monkeypatch.setattr(
        module,
        "load_df",
        lambda *_args, **_kwargs: pd.DataFrame(
            {
                "axis_a": [0, 0, 1, 1, 2, 2],
                "axis_b": [10, 11, 12, 13, 14, 15],
                "color_axis": ["blue"] * 6,
            }
        ),
    )
    monkeypatch.setattr(module, "_maybe_smooth_long_column", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(module, "__bary_visualisation", lambda *args, **kwargs: None)
    monkeypatch.setattr(module.Path, "mkdir", lambda *args, **kwargs: None, raising=False)
    monkeypatch.setattr(module, "open", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")), raising=False)
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=session_state,
            sidebar=sidebar,
            warning=lambda *args, **kwargs: None,
            error=lambda *args, **kwargs: None,
            slider=lambda *args, **kwargs: 10,
            markdown=lambda *args, **kwargs: None,
            columns=lambda n: [_ColumnContext() for _ in range(n)],
            selectbox=lambda label, options, **kwargs: {
                "Correlated variables pair": "axis_a",
                "Correlated variables": "axis_b",
                "Color": "color_axis",
                "Format": "png",
            }.get(label, options[0] if options else None),
            text_input=lambda *args, **kwargs: "figure",
            info=lambda *args, **kwargs: None,
        ),
    )

    env = SimpleNamespace(target="demo_bary", projects=["demo_bary"], app_settings_file=settings_path)
    module.page(env)

    assert session_state[module.DF_FILE_KEY] == "dataset.csv"


def test_view_barycentric_main_reports_outer_exception(monkeypatch) -> None:
    module = _load_module()
    errors: list[str] = []

    monkeypatch.setattr(
        module,
        "resolve_active_app_path",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("arg boom")),
    )
    monkeypatch.setattr(
        module,
        "st",
        SimpleNamespace(
            session_state=_State(),
            error=errors.append,
            caption=lambda _message: None,
            code=lambda _message, **_kwargs: None,
        ),
    )

    module.main()

    assert any("arg boom" in message for message in errors)


@pytest.mark.parametrize("options,current,default,expected", [
    ([], "saved", "fallback", None),
    (["x", "y"], "removed", "y", "y"),
    (["x", "y"], "removed", "missing", "x"),
    (["x", "y"], "y", "x", "y"),
])
def test_barycentric_choice_repair_preserves_valid_selection(monkeypatch, options, current, default, expected):
    module = _load_module()
    state = {"selected": current}
    monkeypatch.setattr(module, "st", SimpleNamespace(session_state=state))
    assert module._ensure_choice_state("selected", options, default) == expected
    assert state["selected"] == (current if not options else expected)
