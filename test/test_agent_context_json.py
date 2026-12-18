"""Machine output stays compact without dropping router evidence."""

import json

import pytest

from tools import agent_context_router as router


@pytest.mark.parametrize("check", [False, True])
def test_json_output_matches_full_router_payload(capsys, check):
    path = "src/agilab/pages/PROJECT_EDITOR.py"
    prompt = 'Fix "sidebar" state — preserve é'
    if check:
        args = ["--check"]
        expected = router.validate_rules(
            json.loads(router.DEFAULT_RULES.read_text(encoding="utf-8"))
        )
    else:
        args = ["--files", path, "--prompt", prompt, "--profile", "tokki"]
        expected = router.recommend_context(
            files=[path], prompt=prompt, profile="tokki"
        )

    assert router.main([*args, "--json"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output) == expected
    assert output == json.dumps(expected, separators=(",", ":"), sort_keys=True) + "\n"
