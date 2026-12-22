"""
test_feature_schema.py — Tests del esquema de harness/featureslist.json.

Cubre las reglas de validación (formato de id, estados, integridad referencial,
campos requeridos por estado, unicidad de IDs) y las utilidades que comparten
init.sh y evals/runner.py.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agents.tools.feature_schema import (
    VALID_STATUSES,
    Feature,
    FeaturesList,
    summary,
    touched_file_conflicts,
    validate_json,
    validate_json_quiet,
)


# -- Feature: campos básicos ---------------------------------------------------
def test_feature_valida_con_lo_minimo():
    f = Feature(id="DATA-001", title="x", description="x", acceptance_criteria=["a"])
    assert f.id == "DATA-001"
    assert f.status == "pending"
    assert f.depends_on == []
    assert f.touched_files == []


def test_feature_con_todos_los_campos():
    f = Feature(
        id="API-002", title="Crear endpoint", description="GET /users",
        acceptance_criteria=["devuelve 200", "devuelve lista"], status="in_progress",
        depends_on=["DATA-001"], touched_files=["app/users.py"],
        started="2026-12-01", review_rounds=2, closed=None,
    )
    assert f.status == "in_progress"
    assert f.touched_files == ["app/users.py"]
    assert f.review_rounds == 2


# -- Feature: validación de id (PREFIX-NNN) ------------------------------------
@pytest.mark.parametrize(
    ("id_value", "debe_rechazar"),
    [
        ("bad", True),            # sin guion ni número
        ("X-0", True),            # un solo dígito
        ("x-01", True),           # minúsculas
        ("DATA-01", False),       # 2 dígitos → OK
        ("FEATURE-1234", False),  # 4 dígitos → OK
        ("A-B-01", True),         # guion extra
        ("DATA01", True),         # sin guion
        ("DATA-01-extra", True),  # guion extra después
    ],
)
def test_validacion_id(id_value: str, debe_rechazar: bool) -> None:
    if debe_rechazar:
        with pytest.raises(ValueError):
            Feature(id=id_value, title="x", description="x", acceptance_criteria=["a"])
    else:
        f = Feature(id=id_value, title="x", description="x", acceptance_criteria=["a"])
        assert f.id == id_value


# -- Feature: validación de status --------------------------------------------
@pytest.mark.parametrize(
    ("status", "debe_rechazar", "extra"),
    [
        ("pending", False, {}),
        ("spec_ready", False, {}),
        ("in_progress", False, {"started": "2026-12-01"}),
        ("done", False, {"closed": "2026-12-01"}),
        ("blocked", False, {}),
        ("TODO", True, {}),
        ("donee", True, {}),
        ("PENDING", True, {}),
        ("", True, {}),
    ],
)
def test_validacion_status(status: str, debe_rechazar: bool, extra: dict) -> None:
    if debe_rechazar:
        with pytest.raises(ValueError):
            Feature(id="T-01", title="x", description="x",
                    acceptance_criteria=["a"], status=status)
    else:
        f = Feature(id="T-01", title="x", description="x",
                    acceptance_criteria=["a"], status=status, **extra)
        assert f.status == status


def test_los_estados_validos_son_los_cinco_del_arnes():
    assert VALID_STATUSES == frozenset(("pending", "spec_ready", "in_progress", "done", "blocked"))


# -- Feature: acceptance_criteria ---------------------------------------------
def test_criterios_vacios_rechaza():
    with pytest.raises(ValueError):
        Feature(id="T-01", title="x", description="x", acceptance_criteria=[])


def test_criterios_solo_espacios_rechaza():
    with pytest.raises(ValueError):
        Feature(id="T-01", title="x", description="x", acceptance_criteria=["   ", ""])


def test_criterios_se_limpian():
    f = Feature(id="T-01", title="x", description="x",
                acceptance_criteria=["  hacer algo  ", "otra cosa"])
    assert f.acceptance_criteria == ["hacer algo", "otra cosa"]


# -- Feature: consistencia de status ------------------------------------------
def test_done_requiere_closed():
    with pytest.raises(ValueError):
        Feature(id="T-01", title="x", description="x",
                acceptance_criteria=["a"], status="done")


def test_in_progress_requiere_started():
    with pytest.raises(ValueError):
        Feature(id="T-01", title="x", description="x",
                acceptance_criteria=["a"], status="in_progress")


# -- FeaturesList --------------------------------------------------------------
def _feat(fid: str, **kw) -> Feature:
    return Feature(id=fid, title="x", description="x", acceptance_criteria=["a"], **kw)


def test_featureslist_requiere_project():
    with pytest.raises(ValueError):
        FeaturesList(features=[_feat("T-01")])


def test_featureslist_version_minimo_1():
    with pytest.raises(ValueError):
        FeaturesList(version=0, project="test", features=[_feat("T-01")])


def test_featureslist_ids_duplicados_rechazan():
    with pytest.raises(ValueError):
        FeaturesList(project="test", features=[_feat("T-01"), _feat("T-01")])


def test_featureslist_depends_on_roto_rechaza():
    with pytest.raises(ValueError):
        FeaturesList(project="test", features=[_feat("T-01", depends_on=["NO-EXISTE"])])


def test_featureslist_valido():
    doc = FeaturesList(project="test", features=[_feat("T-01"), _feat("T-02", depends_on=["T-01"])])
    assert len(doc.features) == 2


# -- validate_json() -----------------------------------------------------------
def test_validate_json_fichero_no_existe(tmp_path: Path) -> None:
    ok, errs = validate_json(tmp_path / "no_existe.json")
    assert ok is False
    assert "No existe" in errs[0]


def test_validate_json_json_invalido(tmp_path: Path) -> None:
    (tmp_path / "f.json").write_text("{bad json")
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is False
    assert "no es JSON válido" in errs[0]


def test_validate_json_no_es_dict(tmp_path: Path) -> None:
    (tmp_path / "f.json").write_text("[1, 2, 3]")
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is False
    assert "objeto JSON" in errs[0]


def test_validate_json_falta_features(tmp_path: Path) -> None:
    (tmp_path / "f.json").write_text(json.dumps({"project": "x"}))
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is False
    assert '"features"' in errs[0]


def test_validate_json_features_no_es_lista(tmp_path: Path) -> None:
    (tmp_path / "f.json").write_text(json.dumps({"project": "x", "features": "no lista"}))
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is False
    assert "debe ser una lista" in errs[0]


def test_validate_json_schema_valido(tmp_path: Path) -> None:
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x", "acceptance_criteria": ["a"]}
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is True
    assert errs == []


def test_validate_json_status_invalido(tmp_path: Path) -> None:
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x",
         "acceptance_criteria": ["a"], "status": "TODO"}
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    ok, errs = validate_json(tmp_path / "f.json")
    assert ok is False
    assert "Schema inválido" in errs[0]


def test_validate_json_ignora_campos_extra(tmp_path: Path) -> None:
    """Un backlog puede llevar notas propias sin dejar de ser válido."""
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x",
         "acceptance_criteria": ["a"], "nota": "propia"}
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    assert validate_json(tmp_path / "f.json")[0] is True


# -- validate_json_quiet() -----------------------------------------------------
def test_validate_json_quiet_ok(tmp_path: Path) -> None:
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x", "acceptance_criteria": ["a"]}
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    assert validate_json_quiet(tmp_path / "f.json") is True


def test_validate_json_quiet_bad(tmp_path: Path) -> None:
    (tmp_path / "f.json").write_text("not json")
    assert validate_json_quiet(tmp_path / "f.json") is False


# -- summary() -----------------------------------------------------------------
def test_summary_cuenta_por_estado(tmp_path: Path) -> None:
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x", "acceptance_criteria": ["a"], "status": "pending"},
        {"id": "T-02", "title": "y", "description": "y", "acceptance_criteria": ["b"], "status": "pending"},
        {"id": "T-03", "title": "z", "description": "z", "acceptance_criteria": ["c"], "status": "done", "closed": "2026-01-01"},
        {"id": "T-04", "title": "w", "description": "w", "acceptance_criteria": ["d"], "status": "blocked"},
        {"id": "T-05", "title": "v", "description": "v", "acceptance_criteria": ["e"], "status": "in_progress", "started": "2026-12-01"},
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    s = summary(tmp_path / "f.json")
    assert s["total"] == 5
    assert s["counts"]["pending"] == 2
    assert s["counts"]["done"] == 1
    assert s["counts"]["blocked"] == 1
    assert s["counts"]["in_progress"] == 1


def test_summary_in_progress_en_lista(tmp_path: Path) -> None:
    datos = {"project": "test", "features": [
        {"id": "T-01", "title": "x", "description": "x", "acceptance_criteria": ["a"], "status": "in_progress", "started": "2026-12-01"},
        {"id": "T-02", "title": "y", "description": "y", "acceptance_criteria": ["b"], "status": "in_progress", "started": "2026-12-02"},
    ]}
    (tmp_path / "f.json").write_text(json.dumps(datos))
    assert summary(tmp_path / "f.json")["in_progress"] == ["T-01", "T-02"]


def test_summary_next_prefiere_in_progress():
    datos = {"project": "test", "features": [
        {"id": "P-01", "title": "Pending primero", "description": "x", "acceptance_criteria": ["a"], "status": "pending"},
        {"id": "I-01", "title": "In progress segundo", "description": "y", "acceptance_criteria": ["b"], "status": "in_progress", "started": "2026-12-01"},
    ]}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "f.json"
        path.write_text(json.dumps(datos))
        assert summary(path)["next"]["id"] == "I-01"


def test_summary_no_existe(tmp_path: Path) -> None:
    s = summary(tmp_path / "no.json")
    assert "error" in s
    assert "No existe" in s["error"]


# -- touched_file_conflicts ----------------------------------------------------
def test_conflictos_detecta_fichero_compartido():
    features = [
        {"id": "A-001", "status": "in_progress", "touched_files": ["src/x.py"]},
        {"id": "B-001", "status": "in_progress", "touched_files": ["src/x.py", "src/y.py"]},
    ]
    assert touched_file_conflicts(features) == {"src/x.py": ["A-001", "B-001"]}


def test_conflictos_ignora_features_cerradas():
    features = [
        {"id": "A-001", "status": "done", "touched_files": ["src/x.py"]},
        {"id": "B-001", "status": "in_progress", "touched_files": ["src/x.py"]},
    ]
    assert touched_file_conflicts(features) == {}


def test_conflictos_acepta_el_documento_entero():
    datos = {"features": [
        {"id": "A-001", "status": "in_progress", "touched_files": ["src/x.py"]},
        {"id": "B-001", "status": "in_progress", "touched_files": ["src/x.py"]},
    ]}
    assert touched_file_conflicts(datos) == {"src/x.py": ["A-001", "B-001"]}


# -- el backlog real del proyecto (si lo hay) ---------------------------------
def test_validate_json_del_backlog_del_proyecto() -> None:
    path = Path("harness/featureslist.json")
    if not path.exists():
        pytest.skip("sin harness/featureslist.json en el cwd (template sin renderizar)")
    ok, errs = validate_json(path)
    assert ok is True, f"Errores: {errs}"
