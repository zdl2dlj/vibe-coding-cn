"""auto-dev-loop workflow_engine/runner.py 的单元测试。

轻量状态机调度器，覆盖：
- load_state / save_state：状态读写与默认值
- next_step：步骤流转与边界
- get_run_id / get_artifact_path：run id 与产物路径
- run_step：单步执行（含 prompt 缺失分支）
- start_workflow：完整闭环落盘
"""

import importlib.util
import json
from pathlib import Path

import pytest

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "runner.py"
)


def _load_module():
    spec = importlib.util.spec_from_file_location("runner_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = _load_module()


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """把 runner 的路径常量重定向到临时目录，避免污染真实仓库状态。"""
    state_file = tmp_path / "state" / "current_step.json"
    artifacts_dir = tmp_path / "artifacts"
    prompts_dir = tmp_path / "prompts"
    prompts_dir.mkdir(parents=True)

    # 为每个步骤准备 prompt 文件，使 run_step 可以正常执行
    for step, filename in runner.STEP_MAP.items():
        (prompts_dir / filename).write_text(f"prompt for {step}", encoding="utf-8")

    monkeypatch.setattr(runner, "STATE_FILE", state_file)
    monkeypatch.setattr(runner, "ARTIFACTS_DIR", artifacts_dir)
    monkeypatch.setattr(runner, "PROMPTS_DIR", prompts_dir)
    return tmp_path


# --- next_step --------------------------------------------------------------

@pytest.mark.parametrize(
    "current, expected",
    [
        ("step1", "step2"),
        ("step2", "step3"),
        ("step4", "step5"),
        ("step5", None),
        ("unknown", None),
    ],
)
def test_next_step(current, expected):
    assert runner.next_step(current) == expected


# --- load_state / save_state ------------------------------------------------

def test_load_state_default_when_missing(sandbox):
    state = runner.load_state()
    assert state == {"run_id": None, "step": None, "status": "idle"}


def test_save_and_load_state_roundtrip(sandbox):
    payload = {"run_id": "20240101T000000", "step": "step2", "status": "running"}
    runner.save_state(payload)
    assert runner.STATE_FILE.exists()
    assert runner.load_state() == payload


def test_save_state_creates_parent_dir(sandbox):
    assert not runner.STATE_FILE.parent.exists()
    runner.save_state({"status": "idle"})
    assert runner.STATE_FILE.parent.is_dir()


# --- get_run_id / get_artifact_path -----------------------------------------

def test_get_run_id_format():
    run_id = runner.get_run_id()
    assert len(run_id) == 15
    assert run_id[8] == "T"
    assert run_id.replace("T", "").isdigit()


def test_get_artifact_path_creates_dir(sandbox):
    path = runner.get_artifact_path("run123", "step1")
    assert path == runner.ARTIFACTS_DIR / "run123" / "step1.json"
    assert path.parent.is_dir()


def test_get_artifact_path_custom_ext(sandbox):
    path = runner.get_artifact_path("run123", "step2", ext="txt")
    assert path.name == "step2.txt"


# --- run_step ---------------------------------------------------------------

def test_run_step_missing_prompt_returns_none(sandbox):
    # 删除 step1 的 prompt 文件以触发缺失分支
    (runner.PROMPTS_DIR / runner.STEP_MAP["step1"]).unlink()
    result = runner.run_step("step1", {"run_id": "r1"})
    assert result is None


def test_run_step_success_writes_artifact_and_state(sandbox):
    state = {"run_id": "r1"}
    result = runner.run_step("step1", state)

    assert result["step"] == "step1"
    assert result["status"] == "success"
    # 状态被更新为 running 并落盘
    saved = runner.load_state()
    assert saved["step"] == "step1"
    assert saved["status"] == "running"
    # 产物落盘且内容一致
    artifact = runner.ARTIFACTS_DIR / "r1" / "step1.json"
    assert artifact.exists()
    assert json.loads(artifact.read_text(encoding="utf-8"))["step"] == "step1"


def test_run_step_generates_run_id_when_absent(sandbox):
    result = runner.run_step("step1", {})
    assert result is not None
    saved = runner.load_state()
    assert saved["run_id"]  # 自动生成


# --- start_workflow ---------------------------------------------------------

def test_start_workflow_completes(sandbox):
    runner.start_workflow()
    state = runner.load_state()
    assert state["status"] == "completed"
    assert state["target_step"] == "done"
    # 五个步骤的产物均落盘
    run_dir = runner.ARTIFACTS_DIR / state["run_id"]
    for step in runner.STEP_FLOW:
        assert (run_dir / f"{step}.json").exists()


def test_start_workflow_aborts_on_missing_prompt(sandbox):
    (runner.PROMPTS_DIR / runner.STEP_MAP["step3"]).unlink()
    runner.start_workflow()
    state = runner.load_state()
    assert state["status"] == "error"


def test_start_workflow_reads_input_file(sandbox, tmp_path):
    input_file = tmp_path / "input.json"
    input_file.write_text(json.dumps({"goal": "demo"}), encoding="utf-8")
    runner.start_workflow(str(input_file))
    assert runner.load_state()["status"] == "completed"
