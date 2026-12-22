"""
agents.tools.feature_schema — Esquema de harness/featureslist.json.

"El spell checker del modelo de negocio": si las features no pasan el esquema,
nada de lo que se escriba encima tiene contra qué validar. Este módulo es el
único punto de validación; init.sh y evals/runner.py lo importan en vez de
replicar las mismas reglas.

Sin dependencias (stdlib): el arnés tiene que poder validar el backlog en un
repo recién clonado, antes de instalar nada, y pydantic solo está presente si
el proyecto activó el extra de la API.

Campos de una feature:
    id: str — identificador único (formato PREFIX-NNN)
    title/description: str — qué es
    acceptance_criteria: list[str] — criterios (mínimo 1)
    status: str — pending | spec_ready | in_progress | done | blocked
    depends_on: list[str] — IDs de dependencias (referencial)
    touched_files: list[str] — ficheros reclamados por la feature abierta
    owner: str | None — agente que la tiene abierta
    started/closed: str | None — fecha de inicio/cierre (YYYY-MM-DD)
    review_rounds: int — rondas de revisión acumuladas
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VALID_STATUSES = frozenset(("pending", "spec_ready", "in_progress", "done", "blocked"))
_ID_PATTERN = re.compile(r"^[A-Z]+-\d{2,}$")


def _texto(valor: Any, campo: str, *, obligatorio: bool = True) -> str:
    if not isinstance(valor, str):
        raise ValueError(f"{campo} debe ser texto, no {type(valor).__name__}")
    if obligatorio and not valor.strip():
        raise ValueError(f"{campo} no puede estar vacío")
    return valor


def _lista_de_texto(valor: Any, campo: str) -> list[str]:
    if not isinstance(valor, list) or not all(isinstance(x, str) for x in valor):
        raise ValueError(f"{campo} debe ser una lista de textos")
    return valor


@dataclass(frozen=True)
class Feature:
    id: str = ""
    title: str = ""
    description: str = ""
    acceptance_criteria: list[str] = field(default_factory=list)
    status: str = "pending"
    depends_on: list[str] = field(default_factory=list)
    touched_files: list[str] = field(default_factory=list)
    owner: str | None = None
    started: str | None = None
    review_rounds: int = 0
    closed: str | None = None

    def __post_init__(self) -> None:
        _texto(self.id, "id")
        if not _ID_PATTERN.match(self.id):
            raise ValueError(f"id debe ser PREFIX-NNN (ej. DATA-001), got '{self.id}'")
        _texto(self.title, "title")
        _texto(self.description, "description")
        _lista_de_texto(self.acceptance_criteria, "acceptance_criteria")
        criterios = [c.strip() for c in self.acceptance_criteria if c.strip()]
        if not criterios:
            raise ValueError("acceptance_criteria debe tener al menos un criterio no vacío")
        object.__setattr__(self, "acceptance_criteria", criterios)
        _texto(self.status, "status")
        if self.status not in VALID_STATUSES:
            raise ValueError(f"status debe ser {sorted(VALID_STATUSES)}, got '{self.status}'")
        _lista_de_texto(self.depends_on, "depends_on")
        if any(not d.strip() for d in self.depends_on):
            raise ValueError("depends_on no puede tener ids vacíos")
        _lista_de_texto(self.touched_files, "touched_files")
        if any(not f.strip() for f in self.touched_files):
            raise ValueError("touched_files no puede tener rutas vacías")
        if self.owner is not None:
            _texto(self.owner, "owner", obligatorio=False)
        for campo in ("started", "closed"):
            valor = getattr(self, campo)
            if valor is not None:
                _texto(valor, campo, obligatorio=False)
        if not isinstance(self.review_rounds, int) or self.review_rounds < 0:
            raise ValueError("review_rounds debe ser un entero >= 0")
        if self.status == "done" and not self.closed:
            raise ValueError(f"{self.id}: status='done' requiere el campo 'closed'")
        if self.status == "in_progress" and not self.started:
            raise ValueError(f"{self.id}: status='in_progress' requiere el campo 'started'")


@dataclass(frozen=True)
class FeaturesList:
    version: int = 1
    project: str = ""
    features: list[Feature] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not isinstance(self.version, int) or self.version < 1:
            raise ValueError("version debe ser un entero >= 1")
        _texto(self.project, "project")
        if not self.features:
            raise ValueError("features debe tener al menos una feature")
        ids = [f.id for f in self.features]
        if len(ids) != len(set(ids)):
            vistos: set[str] = set()
            dupes = [i for i in ids if i in vistos or vistos.add(i)]  # type: ignore[func-returns-value]
            raise ValueError(f"IDs duplicados: {', '.join(dupes)}")
        todas = set(ids)
        rotas = [
            f"'{f.id}' depends_on='{dep}'"
            for f in self.features
            for dep in f.depends_on
            if dep not in todas
        ]
        if rotas:
            raise ValueError(f"Referencias rotas: {'; '.join(rotas)}")


_FEATURE_FIELDS = frozenset(
    ("id", "title", "description", "acceptance_criteria", "status", "depends_on",
     "touched_files", "owner", "started", "review_rounds", "closed")
)


def _feature_desde_dict(raw: Any, index: int) -> Feature:
    if not isinstance(raw, dict):
        raise ValueError(f"feature #{index} no es un objeto")
    # Los campos desconocidos se ignoran (igual que un schema tolerante): un
    # backlog puede llevar notas propias sin dejar de ser válido.
    return Feature(**{k: v for k, v in raw.items() if k in _FEATURE_FIELDS})


def validate_json(path: Path) -> tuple[bool, list[str]]:
    """Valida un featureslist.json contra el esquema. Devuelve (ok, errores)."""
    if not path.exists():
        return False, [f"No existe {path}"]
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return False, [f"Error leyendo {path}: {exc}"]
    try:
        datos = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, [f"{path} no es JSON válido: {exc}"]
    if not isinstance(datos, dict):
        return False, ["featureslist.json debe ser un objeto JSON, no un array ni un scalar"]
    if "features" not in datos:
        return False, ['falta la clave "features" en featureslist.json']
    if not isinstance(datos["features"], list):
        return False, [f'"features" debe ser una lista, no {type(datos["features"]).__name__}']

    try:
        features = [_feature_desde_dict(f, i) for i, f in enumerate(datos["features"])]
        FeaturesList(
            version=datos.get("version", 1),
            project=datos.get("project", ""),
            features=features,
        )
    except (TypeError, ValueError) as exc:
        return False, [f"Schema inválido: {exc}"]
    return True, []


def validate_json_quiet(path: Path) -> bool:
    """Versión silenciosa: True/False."""
    ok, _ = validate_json(path)
    return ok


def touched_file_conflicts(datos: dict | list) -> dict[str, list[str]]:
    """{fichero: [ids]} reclamado por más de una feature in_progress.

    Varias features abiertas a la vez es trabajo en paralelo legítimo; solo es
    un problema si comparten `touched_files` y dos agentes van a pisarse. Acepta
    el documento entero de featureslist.json o la lista de features.
    """
    features = datos.get("features", []) if isinstance(datos, dict) else datos
    reclamados: dict[str, list[str]] = {}
    for feat in features:
        if not isinstance(feat, dict) or feat.get("status") != "in_progress":
            continue
        for f in feat.get("touched_files", []) or []:
            reclamados.setdefault(f, []).append(str(feat.get("id", "?")))
    return {f: ids for f, ids in reclamados.items() if len(ids) > 1}


def summary(path: Path) -> dict[str, Any]:
    """Resumen del backlog: counts por estado, in_progress y próxima tarea.

    Devuelve {"counts": {...}, "total": N, "in_progress": [...],
    "next": {...} | None}, o {"error": mensaje} si el fichero no es válido.
    """
    if not path.exists():
        return {"error": f"No existe {path}"}
    try:
        datos = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return {"error": str(exc)}
    if not isinstance(datos, dict):
        return {"error": "featureslist.json debe ser un objeto JSON"}
    features = datos.get("features")
    if not isinstance(features, list):
        return {"error": '"features" debe ser una lista'}

    counts: dict[str, int] = {s: 0 for s in sorted(VALID_STATUSES)}
    for f in features:
        if isinstance(f, dict):
            s = f.get("status", "pending")
            counts[s] = counts.get(s, 0) + 1

    in_progress = [
        f["id"] for f in features if isinstance(f, dict) and f.get("status") == "in_progress"
    ]
    next_task = None
    for f in features:
        if not isinstance(f, dict):
            continue
        if f.get("status") == "in_progress":
            next_task = {"id": f["id"], "title": f["title"], "status": f["status"]}
            break
        if next_task is None and f.get("status") == "pending":
            next_task = {"id": f["id"], "title": f["title"], "status": f["status"]}

    return {
        "counts": counts,
        "total": len(features),
        "in_progress": in_progress,
        "next": next_task,
    }
