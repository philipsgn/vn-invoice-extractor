"""Execute the notebook integrity guards with tiny tensors; never train/load AI models."""
import ast
from contextlib import nullcontext
import json
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import types

import pytest


NOTEBOOK = Path(__file__).resolve().parents[1] / "kaggle/kaggle-train-all-in-one-layoutlmv3.ipynb"


def _cells():
    return json.loads(NOTEBOOK.read_text(encoding="utf-8"))["cells"]


def _code():
    return "\n".join("".join(c.get("source", [])) for c in _cells() if c["cell_type"] == "code" and not any(line.lstrip().startswith("!") for line in c.get("source", [])))


class Tensor:
    def __init__(self, values):
        self.values = list(values)
        self.device = "cpu"
        self.shape = (1, len(self.values))
        self.grad = None

    def detach(self):
        return self

    def to(self, _):
        return self


class Torch:
    @staticmethod
    def isfinite(tensor):
        return SimpleNamespace(all=lambda: SimpleNamespace(item=lambda: all(math.isfinite(x) for x in tensor.values)))

    @staticmethod
    def is_tensor(value):
        return isinstance(value, Tensor)

    no_grad = staticmethod(nullcontext)


class Model:
    def __init__(self):
        self.weight = Tensor([1.0, 2.0])
        self.buffer = Tensor([0.0])
        self.logits = Tensor([0.3, 0.7])
        self.training = True
        self.forward_calls = 0

    def named_parameters(self):
        return iter([("weight", self.weight)])

    def parameters(self):
        return iter([self.weight])

    def named_buffers(self):
        return iter([("running", self.buffer)])

    def eval(self):
        self.training = False

    def train(self, mode=True):
        self.training = mode

    def to(self, _):
        return self

    def __call__(self, **inputs):
        assert "input_ids" in inputs
        assert "labels" not in inputs
        self.forward_calls += 1
        return SimpleNamespace(logits=self.logits)


class TrainerBase:
    def __init__(self, *args, **kwargs):
        self.model = kwargs["model"]
        self.saved = []

    def save_model(self, output_dir=None, _internal_call=False):
        self.saved.append(output_dir)

    def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
        result = (getattr(model, "loss", Tensor([1.0])), SimpleNamespace(logits=model.logits))
        return result if return_outputs else result[0]

    def training_step(self, model, inputs, *args, **kwargs):
        return Tensor([1.0])


def _guards():
    tree = ast.parse(_code())
    wanted = {"assert_finite_model_tensors", "assert_model_integrity", "IntegrityCheckedTrainer", "FiniteTrainingCallback"}
    nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in wanted]
    assert {n.name for n in nodes} == wanted
    namespace = {"torch": Torch, "Trainer": TrainerBase, "TrainerCallback": object}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(NOTEBOOK), "exec"), namespace)
    return namespace


def test_notebook_uses_fp32_and_explicit_numerical_safety_configuration():
    tree = ast.parse(_code())
    call = next(n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "TrainingArguments")
    values = {k.arg: ast.literal_eval(k.value) for k in call.keywords if k.arg in {"fp16", "bf16", "max_grad_norm", "logging_nan_inf_filter"}}
    assert values == {"fp16": False, "bf16": False, "max_grad_norm": 1.0, "logging_nan_inf_filter": False}


def test_pre_save_gate_checks_buffers_parameters_and_real_forward():
    guard = _guards()["assert_model_integrity"]
    model = Model()
    report = guard(model, {"input_ids": Tensor([1, 2]), "labels": Tensor([0, 1])})
    assert report["all_finite"] is True
    assert model.forward_calls == 1
    assert model.training is True
    for attr in ("weight", "buffer", "logits"):
        broken = Model()
        setattr(broken, attr, Tensor([float("nan")]))
        with pytest.raises(RuntimeError, match="nonfinite|NaN|Inf"):
            guard(broken, {"input_ids": Tensor([1])})
        assert broken.training is True


def test_all_trainer_save_paths_reject_corruption_before_writing():
    guards = _guards()
    model = Model()
    trainer = guards["IntegrityCheckedTrainer"](model=model, integrity_probe_batch={"input_ids": Tensor([1])})
    trainer.save_model("clean")
    assert trainer.saved == ["clean"]
    model.buffer = Tensor([float("inf")])
    with pytest.raises(RuntimeError):
        trainer.save_model("corrupt", _internal_call=True)
    assert trainer.saved == ["clean"]


def test_training_guard_rejects_nonfinite_logits_gradients_and_optimizer_results():
    guards = _guards()
    model = Model()
    trainer = guards["IntegrityCheckedTrainer"](model=model, integrity_probe_batch={"input_ids": Tensor([1])})
    model.loss = Tensor([float("nan")])
    with pytest.raises(RuntimeError):
        trainer.compute_loss(model, {"input_ids": Tensor([1])})
    del model.loss
    model.logits = Tensor([float("inf")])
    with pytest.raises(RuntimeError):
        trainer.compute_loss(model, {"input_ids": Tensor([1])})
    model.logits = Tensor([1.0])
    model.weight.grad = Tensor([float("nan")])
    with pytest.raises(RuntimeError):
        trainer.training_step(model, {"input_ids": Tensor([1])})
    model.weight = Tensor([float("inf")])
    with pytest.raises(RuntimeError):
        guards["FiniteTrainingCallback"]().on_step_end(None, None, None, model=model)


def test_final_save_and_optional_upload_both_revalidate_before_publication():
    code = _code()
    tree = ast.parse(code)
    save = next(n for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == "save_model")
    assert any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "final_integrity_report" for t in n.targets) and n.lineno < save.lineno for n in tree.body)
    upload = next(c for c in _cells() if "ENABLE_HF_UPLOAD" in "".join(c.get("source", [])))
    upload_code = "".join(upload["source"])
    assert "get_secret(\"HF_TOKEN\")" in upload_code
    assert "assert_model_integrity" in upload_code
    assert "integrity_passed" in upload_code
    assert "model.safetensors" in upload_code
    assert "upload_folder" in upload_code
    assert "upload_info.oid" in upload_code
    assert "ENABLE_HF_UPLOAD = False" in upload_code
    assert "print(hf_token" not in upload_code


def test_optional_upload_cannot_publish_before_saved_checkpoint_gate(tmp_path, monkeypatch, capsys):
    upload_code = next("".join(c.get("source", [])) for c in _cells() if "ENABLE_HF_UPLOAD" in "".join(c.get("source", [])))
    tree = ast.parse(upload_code)
    # These are the two opt-in inputs a Kaggle operator edits, not guard logic.
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id == "ENABLE_HF_UPLOAD":
                node.value = ast.Constant(True)
            elif node.targets[0].id == "HF_MODEL_REPO_ID":
                node.value = ast.Constant("test-owner/clean-model")
    compiled = compile(ast.fix_missing_locations(tree), str(NOTEBOOK), "exec")
    calls = []
    secrets = types.ModuleType("kaggle_secrets")
    secrets.UserSecretsClient = lambda: SimpleNamespace(get_secret=lambda key: calls.append(("secret", key)) or "synthetic-secret-only")
    hub = types.ModuleType("huggingface_hub")

    class Hub:
        def __init__(self, token):
            assert token == "synthetic-secret-only"

        def create_repo(self, **kwargs):
            calls.append(("create", kwargs))

        def upload_folder(self, **kwargs):
            calls.append(("upload", kwargs))
            return SimpleNamespace(oid="verified-revision")

    hub.HfApi = Hub
    monkeypatch.setitem(sys.modules, "kaggle_secrets", secrets)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    loaded = Model()
    namespace = {**_guards(), "json": json, "FINAL_DIR": tmp_path,
                 "integrity_probe_batch": {"input_ids": Tensor([1])},
                 "LayoutLMv3ForTokenClassification": SimpleNamespace(from_pretrained=lambda _: loaded)}
    with pytest.raises(RuntimeError, match="has not passed"):
        exec(compiled, namespace)
    assert calls == []
    namespace["integrity_passed"] = True
    (tmp_path / "model.safetensors").write_bytes(b"stub-artifact-test")
    loaded.weight = Tensor([float("nan")])
    with pytest.raises(RuntimeError, match="nonfinite"):
        exec(compiled, namespace)
    assert calls == []
    loaded.weight = Tensor([1.0])
    exec(compiled, namespace)
    assert [c[0] for c in calls] == ["secret", "create", "upload"]
    assert calls[1][1]["private"] is True
    assert "model.safetensors" in calls[2][1]["allow_patterns"]
    assert "hf_token" not in namespace
    printed = capsys.readouterr().out
    assert "verified-revision" in printed
    assert "synthetic-secret-only" not in printed
