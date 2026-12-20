"""The PC task scenarios with an ideal scripted model: the scenarios and checks are right,
and NOVA's plumbing (tool menus, plan tracking, windows by app name) carries them out."""

import pytest

from nova.computer.fake import fake_backend
from nova.services.container import build_services
from tests.conftest import ScriptedProvider
from tests.e2e.test_agent_e2e import run_to_end
from tests.eval.scenarios import SCENARIOS, FakeVision, prepare


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s.name for s in SCENARIOS])
async def test_scenario_with_ideal_model(scenario, tmp_path):
    root = tmp_path / "nova-test"
    root.mkdir()
    computer, fc = fake_backend()
    browser = prepare(scenario, root, fc)
    prov = ScriptedProvider(scenario.ideal(root))
    svc = build_services(tmp_path / "data", computer=computer, browser=browser, provider=prov,
                         db_path=":memory:")
    svc.db.add_folder(str(root.resolve()))
    svc.settings.agent.action_timeout_s = 5
    if scenario.vision:
        svc.settings.model.vision_enabled = True
        svc.engine.vision = FakeVision(scenario.vision)
    t = await run_to_end(svc, scenario.instruction.format(root=root, files=root / "files"), approve=True)
    assert scenario.check(t, fc, browser, root) == "", [(s.tool, s.status, s.result) for s in t.steps]
    # Every model call offered only the task's tools.
    first_menu = {v["properties"]["tool"]["const"]
                  for v in prov.calls[1]["schema"]["properties"]["action"]["anyOf"]}
    if scenario.files:
        assert "launch_app" not in first_menu and "move_files" in first_menu
    if scenario.name.startswith("8 "):  # the wrong path got a hint with the right one
        blocked = next(s for s in t.steps if s.status == "blocked")
        assert f"Did you mean {root / 'files' / 'Docs' / 'b.txt'}?" in blocked.result
    if scenario.name.startswith("9 "):  # Photos' button names did not stop OCR
        assert "read with OCR" in t.steps[-1].result
    if scenario.name.startswith("1 "):
        assert "type_text" not in first_menu
    if scenario.vision:  # vision tools offered, and used only for the icon
        assert "find_by_look" in first_menu
        assert [s.tool for s in t.steps].count("find_by_look") == 1
