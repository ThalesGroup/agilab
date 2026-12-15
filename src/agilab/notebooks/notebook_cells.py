"""Standard notebook cells shared by workflow exports and standalone evidence."""

from typing import Any, Mapping


def _with_cell_id(cell: dict[str, Any], cell_id: str | None) -> dict[str, Any]:
    if cell_id:
        cell["id"] = cell_id
    return cell


def markdown_cell(text: str, *, cell_id: str | None = None) -> dict[str, Any]:
    return _with_cell_id(
        {
            "cell_type": "markdown",
            "metadata": {},
            "source": [
                line if line.endswith("\n") else line + "\n"
                for line in text.splitlines()
            ],
        },
        cell_id,
    )


def code_cell(
    code: str,
    *,
    metadata: Mapping[str, Any] | None = None,
    cell_id: str | None = None,
) -> dict[str, Any]:
    return _with_cell_id(
        {
            "cell_type": "code",
            "execution_count": None,
            "metadata": dict(metadata or {}),
            "outputs": [],
            "source": code.splitlines(keepends=True),
        },
        cell_id,
    )
