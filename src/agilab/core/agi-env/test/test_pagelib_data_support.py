from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from agi_env import pagelib_data_support as support


def test_get_first_match_and_keyword_skips_invalid_items_and_finds_first_match(capsys):
    text, keyword = support.get_first_match_and_keyword(
        [123, "mission-time"],
        [None, "time"],
    )

    captured = capsys.readouterr()
    assert text == "mission-time"
    assert keyword == "time"
    assert "not a string" in captured.out
    assert "not a valid string" in captured.out


def test_get_first_match_and_keyword_handles_empty_inputs():
    assert support.get_first_match_and_keyword([], ["time"]) == (None, None)
    assert support.get_first_match_and_keyword(["alpha"], []) == (None, None)
    assert support.get_first_match_and_keyword(["alpha"], ["time"]) == (None, None)


def test_find_files_filters_hidden_entries_and_respects_recursive_flag(tmp_path, monkeypatch):
    root_csv = tmp_path / "root.csv"
    root_csv.write_text("value\n1\n", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()
    nested_csv = nested / "inner.csv"
    nested_csv.write_text("value\n2\n", encoding="utf-8")
    hidden = tmp_path / ".hidden"
    hidden.mkdir()
    (hidden / "ignored.csv").write_text("value\n3\n", encoding="utf-8")

    real_rglob = Path.rglob
    real_glob = Path.glob

    def _fake_rglob(self, pattern):
        if self == tmp_path and pattern == "*.csv":
            return iter([root_csv, hidden / "ignored.csv", nested_csv])
        return real_rglob(self, pattern)

    def _fake_glob(self, pattern):
        if self == tmp_path and pattern == "*/*.csv":
            return iter([nested_csv])
        return real_glob(self, pattern)

    monkeypatch.setattr(Path, "rglob", _fake_rglob)
    monkeypatch.setattr(Path, "glob", _fake_glob)

    recursive = [path.relative_to(tmp_path).as_posix() for path in support.find_files(tmp_path, ".csv", True)]
    non_recursive = [path.relative_to(tmp_path).as_posix() for path in support.find_files(tmp_path, ".csv", False)]

    assert recursive == ["nested/inner.csv", "root.csv"]
    assert non_recursive == ["nested/inner.csv"]


def test_find_files_raises_with_diagnosis_message(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(NotADirectoryError, match="share unavailable"):
        support.find_files(
            missing,
            diagnose_data_directory_fn=lambda _path: "share unavailable",
        )


def test_find_files_raises_with_generic_message_when_no_diagnosis(tmp_path):
    missing = tmp_path / "missing"

    with pytest.raises(NotADirectoryError, match="not a valid directory"):
        support.find_files(
            missing,
            diagnose_data_directory_fn=lambda _path: None,
        )


def test_load_df_supports_parquet_csv_and_json_inputs(tmp_path):
    csv_path = tmp_path / "time.csv"
    csv_path.write_text(
        "time,value\n1,10\n",
        encoding="utf-8",
    )
    json_path = tmp_path / "items.json"
    json_path.write_text('[{"name": "a"}]', encoding="utf-8")

    loaded_csv = support.load_df(csv_path)
    assert loaded_csv is not None
    assert pd.api.types.is_timedelta64_dtype(loaded_csv.index.dtype)

    loaded_json = support.load_df(json_path, with_index=False)
    assert list(loaded_json["name"]) == ["a"]


@pytest.mark.parametrize("suffix", ["csv", "parquet"])
@pytest.mark.parametrize("kind", ["iso", "seconds"])
def test_timestamp_index_keeps_source_values_and_missing_rows(tmp_path, suffix, kind):
    path = tmp_path / f"trajectory.{suffix}"
    if kind == "iso":
        values = ["2026-10-29T12:34:56Z", None, "2026-10-29T12:34:57.5Z"]
        expected = pd.Timestamp("2026-10-29 12:34:57.5", tz="UTC")
    else:
        values = [0.0, None, 1.5]
        expected = pd.Timedelta(seconds=1.5)
    frame = pd.DataFrame({"timestamp": values, "row": [1, 2, 3]})
    if suffix == "parquet":
        pytest.importorskip("pyarrow")
        frame.to_parquet(path, index=False)
    else:
        frame.to_csv(path, index=False)

    loaded = support.load_df(path)
    assert loaded.index.name == "index"
    assert pd.isna(loaded.index[1])
    assert loaded.index[2] == expected
    pd.testing.assert_frame_equal(loaded.reset_index(drop=True), support.load_df(path, with_index=False))


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["-0.25", "broken", "1.5"], pd.to_timedelta([-0.25, None, 1.5], unit="s")),
        (["0", "bad", "2026"], pd.to_timedelta([0, None, 2026], unit="s")),
        (
            ["2026-03-01T10:00:00Z", "bad", "2026-03-01T11:00:00Z"],
            pd.to_datetime(["2026-03-01 10:00", None, "2026-03-01 11:00"], utc=True),
        ),
    ],
)
def test_timestamp_index_coerces_only_malformed_text(tmp_path, values, expected):
    path = tmp_path / "trajectory.csv"
    pd.DataFrame({"timestamp": values, "row": [1, 2, 3]}).to_csv(path, index=False)

    loaded = support.load_df(path)

    pd.testing.assert_index_equal(loaded.index, expected.rename("index"))
    assert loaded["timestamp"].tolist() == values
    assert loaded["row"].tolist() == [1, 2, 3]


@pytest.mark.parametrize("bad", ["inf", "-inf", "1e90", "2026-01"])
def test_time_index_preserves_seconds_around_one_bad_value(bad):
    values = pd.Series(["0.5", bad, "1.5"], dtype="string")
    expected = pd.to_timedelta(pd.Series([0.5, None, 1.5]), unit="s")
    pd.testing.assert_series_equal(support._time_index(values), expected)


def test_timestamp_index_handles_changes_in_utc_offset(tmp_path):
    path = tmp_path / "clock-change.csv"
    path.write_text(
        "timestamp,value\n2026-03-29T01:00:00+01:00,1\n2026-03-29T04:00:00+02:00,2\n",
        encoding="utf-8",
    )
    loaded = support.load_df(path)
    assert loaded.index.tolist() == [
        pd.Timestamp("2026-03-29 00:00:00", tz="UTC"),
        pd.Timestamp("2026-03-29 02:00:00", tz="UTC"),
    ]


def test_load_df_preserves_native_parquet_times(tmp_path):
    pytest.importorskip("pyarrow")
    path = tmp_path / "trajectory.parquet"
    times = pd.to_datetime(["2026-10-29T12:34:56Z", None])
    pd.DataFrame({"timestamp": times}).to_parquet(path, index=False)
    loaded = support.load_df(path)
    assert loaded.index.equals(pd.DatetimeIndex(loaded["timestamp"]))
    assert loaded.index[0] == times[0]


def test_load_df_folder_loads_json_directory_when_present(tmp_path):
    folder = tmp_path / "dataset"
    folder.mkdir()
    (folder / "a.json").write_text('[{"value": 1}]', encoding="utf-8")

    df = support.load_df(folder, with_index=False)
    assert df is not None
    assert list(df["value"]) == [1]


def test_load_df_covers_empty_dir_parquet_first_column_index_and_non_file_path(tmp_path, monkeypatch):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert support.load_df(empty_dir) is None

    parquet_dir = tmp_path / "parquet-dataset"
    parquet_dir.mkdir()
    parquet_df = pd.DataFrame({"id": [1, 2], "value": [3, 4]})
    parquet_part = parquet_dir / "part.parquet"
    parquet_part.write_text("parquet placeholder\n", encoding="utf-8")
    single_parquet = tmp_path / "single.parquet"
    single_parquet.write_text("parquet placeholder\n", encoding="utf-8")
    monkeypatch.setattr(support.pd, "read_parquet", lambda _path: parquet_df.copy())
    loaded_parquet = support.load_df(parquet_dir)
    assert loaded_parquet is not None
    assert list(loaded_parquet["value"]) == [3, 4]

    latin1_dir = tmp_path / "latin1-dir"
    latin1_dir.mkdir()
    (latin1_dir / "part.csv").write_bytes("name,value\ncaf\xe9,3\n".encode("latin-1"))
    loaded_latin = support.load_df(latin1_dir, with_index=False)
    assert loaded_latin is not None
    assert loaded_latin.iloc[0]["name"] == "café"

    loaded_single = support.load_df(single_parquet, with_index=False)
    assert loaded_single is not None
    assert list(loaded_single["id"]) == [1, 2]

    csv_no_time = tmp_path / "values.csv"
    csv_no_time.write_text("id,value\n1,10\n2,20\n", encoding="utf-8")
    loaded_no_time = support.load_df(csv_no_time)
    assert loaded_no_time is not None
    assert loaded_no_time.index.tolist() == [1, 2]

    fake_path = type(
        "FakePath",
        (),
        {
            "exists": lambda self: True,
            "is_dir": lambda self: False,
            "is_file": lambda self: False,
        },
    )()
    assert support.load_df("ignored", path_type=lambda _path: fake_path) is None

    original_read_csv = support.pd.read_csv
    monkeypatch.setattr(support.pd, "read_csv", lambda *args, **kwargs: None)
    try:
        assert support.load_df(csv_no_time, with_index=False) is None
    finally:
        monkeypatch.setattr(support.pd, "read_csv", original_read_csv)


def test_load_df_preserves_latin1_csv_and_unsupported_returns_none(tmp_path):
    latin1_csv = tmp_path / "latin1.csv"
    latin1_csv.write_bytes("name,value\ncaf\xe9,3\n".encode("latin-1"))
    df = support.load_df(latin1_csv, with_index=False)
    assert df is not None
    assert df.iloc[0]["name"] == "café"
    assert df.index.tolist() == [0]

    assert support.load_df(tmp_path / "unsupported.md") is None


def test_get_df_index_read_files_and_default_behavior(tmp_path):
    target = tmp_path / "a.csv"
    assert support.get_df_index([str(target)], target) == 0
    assert support.get_df_index([], target) is None
    assert support.get_df_index([str(tmp_path / "x.csv")], tmp_path / "missing.csv") == 0
    target.write_text("x\n1\n", encoding="utf-8")
    assert support.get_df_index([str(tmp_path / "x.csv")], target) is None


def test_list_views_and_read_file_lines_and_scan_dir(tmp_path):
    views = tmp_path / "views"
    views.mkdir()
    (views / "demo.py").write_text("print('ok')\n", encoding="utf-8")
    (views / "__init__.py").write_text("", encoding="utf-8")
    nested = tmp_path / "nested"
    nested.mkdir()

    assert support.list_views(views) == [str(views / "demo.py")]

    data = tmp_path / "data.csv"
    data.write_text("a\n1\n", encoding="utf-8")
    assert list(support.read_file_lines(data)) == ["a", "1"]

    assert sorted(support.scan_dir(tmp_path)) == ["nested", "views"]


@pytest.mark.parametrize("entrypoint", ["support", "public"])
@pytest.mark.parametrize(
    ("csv_text", "index_kind", "expected_index", "expected_columns"),
    [
        (
            "time,value,index\n1,10,stale\n2,20,stale\n",
            "time",
            [pd.Timedelta(seconds=1), pd.Timedelta(seconds=2)],
            ["time", "value"],
        ),
        (
            "timestamp,value,index\n2026-10-29 12:34:56,10,stale\n2026-10-30T01:02:03.45,20,stale\n",
            "date",
            [pd.Timestamp("2026-10-29 12:34:56"), pd.Timestamp("2026-10-30 01:02:03.45")],
            ["timestamp", "value"],
        ),
        (
            "date,value,index\n2026-10-29,10,stale\n2026-10-30,20,stale\n",
            "date",
            [pd.Timestamp("2026-10-29"), pd.Timestamp("2026-10-30")],
            ["date", "value"],
        ),
        (
            "id,value,index\n1,10,stale\n2,20,stale\n",
            "fallback",
            [1, 2],
            ["id", "value"],
        ),
    ],
)
def test_load_df_indexing_preserves_public_results_without_inplace_deprecation(
    tmp_path, entrypoint, csv_text, index_kind, expected_index, expected_columns
):
    import warnings

    if entrypoint == "public":
        from agi_env import pagelib

        loader = getattr(pagelib.load_df, "__wrapped__", pagelib.load_df)
    else:
        loader = support.load_df
    csv_path = tmp_path / "indexed.csv"
    csv_path.write_text(csv_text, encoding="utf-8")

    with warnings.catch_warnings():
        warnings.filterwarnings(
            "error",
            message=r"The inplace keyword in DataFrame\.set_index is deprecated.*",
        )
        frame = loader(csv_path, with_index=True)

    assert frame is not None
    assert list(frame.columns) == expected_columns
    assert frame.index.tolist() == expected_index
    assert frame["value"].tolist() == [10, 20]
    assert frame.index.name == ("id" if index_kind == "fallback" else "index")
    if index_kind == "time":
        assert isinstance(frame.index, pd.TimedeltaIndex)
    elif index_kind == "date":
        assert isinstance(frame.index, pd.DatetimeIndex)
