"""
test_harness_agent.py — Tests del agente `harness`.

Lo que se prueba de verdad es la regla del arnés: `finish` no cierra una
feature si la puerta falla o si no hay evidencia. Es la razón de existir del
agente, así que es lo que más tests tiene.
"""

from __future__ import annotations

import json
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agents.agents.harness_agent import HarnessAgent, validate_gherkin

BACKLOG = {
    "version": 1,
    "project": "Test",
    "features": [
        {
            "id": "A-001",
            "title": "Primera",
            "description": "d",
            "acceptance_criteria": ["c1", "c2"],
            "status": "pending",
            "depends_on": [],
        },
        {
            "id": "B-001",
            "title": "Segunda",
            "description": "d",
            "acceptance_criteria": ["c1"],
            "status": "pending",
            "depends_on": ["A-001"],
        },
    ],
}

GATE_OK = """#!/usr/bin/env bash
echo '{"ready": true, "errors": 0, "warnings": 0, "checks": [{"status":"ok","check":"pytest","detail":"3 passed"}]}'
exit 0
"""

GATE_FAIL = """#!/usr/bin/env bash
echo '{"ready": false, "errors": 1, "warnings": 0, "checks": [{"status":"fail","check":"pytest","detail":"1 failed"}]}'
exit 1
"""


def _write_gate(root: Path, body: str) -> None:
    script = root / "init.sh"
    script.write_text(body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def harness(context) -> HarnessAgent:
    (context.root / "harness").mkdir(exist_ok=True)
    (context.root / "harness" / "featureslist.json").write_text(
        json.dumps(BACKLOG, indent=2), encoding="utf-8"
    )
    (context.root / "harness" / "progress").mkdir(exist_ok=True)
    (context.root / "harness" / "progress" / "history.md").write_text("# Historial\n", encoding="utf-8")
    return HarnessAgent(context=context)


# -- lectura del backlog ------------------------------------------------------
def test_status_cuenta_por_estado(harness):
    result = harness.status()
    assert result.success
    assert result.data["counts"]["pending"] == 2
    assert result.data["eligible"] == ["A-001"]  # B-001 depende de A-001


def test_status_sin_backlog_falla(context):
    result = HarnessAgent(context=context).status()
    assert not result.success
    assert "featureslist.json" in result.message


def test_status_con_json_corrupto_falla(context):
    (context.root / "harness").mkdir(exist_ok=True)
    (context.root / "harness" / "featureslist.json").write_text("{roto", encoding="utf-8")
    result = HarnessAgent(context=context).status()
    assert not result.success
    assert "JSON válido" in result.message


def test_status_no_avisa_si_varias_in_progress_no_se_solapan(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "in_progress"
    doc["features"][0]["touched_files"] = ["src/a.py"]
    doc["features"][1]["status"] = "in_progress"
    doc["features"][1]["touched_files"] = ["src/b.py"]
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.status()
    assert result.success
    assert result.warnings == []
    assert result.data["conflicts"] == {}


def test_status_avisa_si_varias_in_progress_comparten_ficheros(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "in_progress"
    doc["features"][0]["touched_files"] = ["src/x.py"]
    doc["features"][1]["status"] = "in_progress"
    doc["features"][1]["touched_files"] = ["src/x.py"]
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.status()
    assert result.success
    assert any("comparten ficheros" in w for w in result.warnings)
    assert result.data["conflicts"] == {"src/x.py": ["A-001", "B-001"]}


def test_next_respeta_dependencias(harness):
    result = harness.next()
    assert result.success
    assert result.data["id"] == "A-001"


def test_next_propone_plan_scope_en_proyecto_sin_spec(harness):
    """Primera vez en un proyecto recién generado: `next` propone `plan scope`
    (la entrevista que construye el spec) en vez de dejar rellenar a mano."""
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"].insert(0, {
        "id": "SCOPE-001", "title": "Definir qué se quiere resolver",
        "description": "d", "acceptance_criteria": ["a"], "status": "pending",
        "depends_on": [],
    })
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    assert not (harness.ctx.root / "references" / "00-objetivo.md").exists()

    result = harness.next()
    assert result.success
    assert result.data["id"] == "SCOPE-001"
    assert result.data.get("sugerencia") == "plan scope"
    assert "plan scope" in result.message


def test_next_con_spec_no_sugiere_scope(harness):
    """Si el spec ya existe, `next` se comporta normal (no propone la entrevista)."""
    (harness.ctx.root / "references").mkdir(exist_ok=True)
    (harness.ctx.root / "references" / "00-objetivo.md").write_text(
        "# Objetivo\n\n## Pregunta\n¿Q?\n", encoding="utf-8"
    )
    result = harness.next()
    assert result.success
    assert result.data.get("sugerencia") != "plan scope"


def test_next_retoma_lo_abierto(harness):
    harness.start(id="A-001")
    result = harness.next()
    assert result.success
    assert result.data["id"] == "A-001"
    assert "Retoma" in result.message


def test_next_sin_elegibles_por_dependencias(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "blocked"
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.next()
    assert not result.success
    assert "depends_on" in result.message or "dependencias" in result.message


# -- abrir --------------------------------------------------------------------
def test_start_marca_in_progress_y_escribe_current(harness):
    result = harness.start(id="A-001")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"
    current = (harness.ctx.root / "harness" / "progress" / "current-A-001.md").read_text()
    assert "A-001" in current
    assert "c1" in current and "c2" in current
    indice = (harness.ctx.root / "harness" / "progress" / "current.md").read_text()
    assert "A-001" in indice


def test_start_sin_id_pide_el_id(harness):
    result = harness.start()
    assert not result.success
    assert result.needs


def test_start_de_feature_inexistente_falla(harness):
    assert not harness.start(id="NO-EXISTE").success


def test_start_permite_varias_sin_solape(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    assert harness.start(id="A-001", files="src/a.py").success
    result = harness.start(id="C-001", files="src/b.py")
    assert result.success


def test_start_rechaza_el_solape_real(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    harness.start(id="A-001", files="src/x.py")
    result = harness.start(id="C-001", files="src/x.py")
    assert not result.success
    assert "A-001" in result.message


def test_start_exige_dependencias_cerradas(harness):
    result = harness.start(id="B-001")
    assert not result.success
    assert "A-001" in result.message


# -- reclamar ficheros (claim / release) -------------------------------------
def test_claim_registra_los_ficheros(harness):
    harness.start(id="A-001")
    result = harness.claim(id="A-001", files="src/x.py;src/y.py")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["touched_files"] == ["src/x.py", "src/y.py"]


def test_claim_sin_ficheros_pide_datos(harness):
    harness.start(id="A-001")
    result = harness.claim(id="A-001")
    assert not result.success
    assert result.needs


def test_claim_sin_id_pide_datos(harness):
    harness.start(id="A-001")
    result = harness.claim(files="src/x.py")
    assert not result.success
    assert result.needs


def test_claim_exige_feature_in_progress(harness):
    result = harness.claim(id="A-001", files="src/x.py")
    assert not result.success
    assert "in_progress" in result.message


def test_claim_rechaza_fichero_reclamado_por_otra_feature(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "in_progress"
    doc["features"][0]["touched_files"] = ["src/x.py"]
    doc["features"][1]["status"] = "in_progress"
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.claim(id="B-001", files="src/x.py;src/y.py")
    assert not result.success
    assert "A-001" in result.message


def test_claim_ignora_ficheros_de_features_cerradas(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "done"
    doc["features"][0]["touched_files"] = ["src/x.py"]
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    harness.start(id="B-001")
    result = harness.claim(id="B-001", files="src/x.py")
    assert result.success


def test_release_libera_los_ficheros(harness):
    harness.start(id="A-001")
    harness.claim(id="A-001", files="src/x.py;src/y.py")
    result = harness.release(id="A-001")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["touched_files"] == []


def test_release_sin_ficheros_es_ok(harness):
    harness.start(id="A-001")
    result = harness.release(id="A-001")
    assert result.success


def test_finish_libera_los_ficheros_reclamados(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.claim(id="A-001", files="src/x.py")
    harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["touched_files"] == []


def test_block_libera_los_ficheros_reclamados(harness):
    harness.start(id="A-001")
    harness.claim(id="A-001", files="src/x.py")
    harness.block(id="A-001", reason="falta el dataset")
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["touched_files"] == []


def test_start_reinicia_los_ficheros_reclamados(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["touched_files"] = ["src/x.py"]
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    harness.start(id="A-001")
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["touched_files"] == []


# -- prioridad por dependencias ------------------------------------------------
def test_next_prioriza_la_que_mas_desbloquea(harness):
    """De dos elegibles, se implementa antes la que desbloquea más features."""
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "done"  # A-001 hecho
    doc["features"].extend([
        {"id": "C-001", "title": "Tercera", "description": "d",
         "acceptance_criteria": ["c"], "status": "pending", "depends_on": ["B-001"]},
        {"id": "D-001", "title": "Independiente", "description": "d",
         "acceptance_criteria": ["c"], "status": "pending", "depends_on": []},
    ])
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.next()
    assert result.success
    assert result.data["id"] == "B-001", "B desbloquea a C; D no desbloquea a nadie"
    assert result.data["prioridad"] == 1


def test_next_respeta_el_orden_del_backlog_en_empates(harness):
    """A igual peso, manda el orden del backlog (sort estable)."""
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "done"  # A-001 hecho
    doc["features"].append({"id": "D-001", "title": "Independiente", "description": "d",
                            "acceptance_criteria": ["c"], "status": "pending",
                            "depends_on": []})
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.next()
    assert result.success
    assert result.data["id"] == "B-001", "B-001 y D-001 pesan igual; gana el orden del backlog"


def test_status_expone_la_prioridad_por_dependientes(harness):
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    doc["features"][0]["status"] = "done"
    doc["features"].append({"id": "C-001", "title": "Tercera", "description": "d",
                            "acceptance_criteria": ["c"], "status": "pending",
                            "depends_on": ["B-001"]})
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))
    result = harness.status()
    assert result.success
    assert result.data["prioridad"]["B-001"] == 1
    assert result.data["prioridad"]["A-001"] == 2  # A → B → C (transitivo)


# -- la puerta ----------------------------------------------------------------
def test_gate_en_verde(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    result = harness.gate()
    assert result.success
    assert result.data["ready"] is True


def test_gate_en_rojo(harness):
    _write_gate(harness.ctx.root, GATE_FAIL)
    result = harness.gate()
    assert not result.success
    assert any("pytest" in w for w in result.warnings)


def test_gate_sin_script_falla(harness):
    result = harness.gate()
    assert not result.success
    assert "init.sh" in result.message


# -- cerrar: la regla que no se salta -----------------------------------------
def test_finish_rechaza_si_la_puerta_falla(harness):
    _write_gate(harness.ctx.root, GATE_FAIL)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="3 passed")
    assert not result.success
    assert "no se cierra" in result.message.lower()
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"  # NO se tocó


def test_finish_rechaza_sin_evidencia(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001")
    assert not result.success
    assert result.needs
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"


def test_finish_cierra_y_escribe_historial(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s", changes="src/x.py")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "done"
    history = (harness.ctx.root / "harness" / "progress" / "history.md").read_text()
    assert "A-001" in history
    assert "3 passed" in history
    assert "src/x.py" in history


def test_finish_retira_la_feature_del_indice(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    assert (harness.ctx.root / "harness" / "progress" / "current-A-001.md").exists()
    harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    current = (harness.ctx.root / "harness" / "progress" / "current.md").read_text()
    assert "A-001" not in current
    assert not (harness.ctx.root / "harness" / "progress" / "current-A-001.md").exists()


def test_finish_desbloquea_la_dependiente(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    result = harness.next()
    assert result.success
    assert result.data["id"] == "B-001"


def test_finish_rechaza_evidencia_afirmacion(harness):
    """'ok' / 'hecho' son afirmaciones, no salida de comando: se rechazan."""
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="ok")
    assert not result.success
    assert result.needs
    assert "comando" in result.message.lower()
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"


def test_finish_rechaza_afirmacion_corta_aunque_tenga_palabras(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="los tests pasan")
    assert not result.success
    assert result.needs


def test_finish_de_algo_ya_cerrado_falla(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.finish(id="A-001", evidence="ok")
    assert not harness.finish(id="A-001", evidence="ok").success


# -- bloquear y registrar -----------------------------------------------------
def test_block_exige_motivo(harness):
    result = harness.block(id="A-001")
    assert not result.success
    assert result.needs


def test_block_guarda_el_motivo(harness):
    result = harness.block(id="A-001", reason="falta el dataset")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "blocked"
    assert doc["features"][0]["blocked_reason"] == "falta el dataset"


def test_record_escribe_el_informe_del_subagente(harness):
    result = harness.record(agent="explorer", id="A-001", content="## Respuesta\nEstá en x.py")
    assert result.success
    path = harness.ctx.root / "harness" / "progress" / "explorer-A-001.md"
    assert path.exists()
    text = path.read_text()
    assert "explorer · A-001" in text
    assert "x.py" in text


def test_record_sin_contenido_pide_datos(harness):
    result = harness.record(agent="explorer", id="A-001")
    assert not result.success
    assert result.needs


# -- añadir -------------------------------------------------------------------
def test_add_crea_feature_pendiente(harness):
    result = harness.add(id="C-001", title="Tercera", criteria="uno;dos")
    assert result.success
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    nueva = doc["features"][-1]
    assert nueva["id"] == "C-001"
    assert nueva["status"] == "pending"
    assert nueva["acceptance_criteria"] == ["uno", "dos"]


def test_add_rechaza_id_duplicado(harness):
    assert not harness.add(id="A-001", title="Otra", criteria="uno").success


def test_add_rechaza_dependencia_inexistente(harness):
    result = harness.add(id="C-001", title="Tercera", criteria="uno", depends_on="NO-EXISTE")
    assert not result.success
    assert "no existen" in result.message


def test_add_sin_criterios_pide_criterios(harness):
    result = harness.add(id="C-001", title="Tercera")
    assert not result.success
    assert result.needs


# -- el bucle evaluador-optimizador está acotado -------------------------------
# implementer <-> reviewer es un patrón adversario, y esos bucles necesitan
# tope: sin él, un reviewer exigente y un implementer que no acierta queman
# contexto indefinidamente sin que nadie lleve la cuenta.

def _rechazar(harness, veces: int) -> list:
    return [
        harness.record(agent="reviewer", id="A-001", verdict="rechazado",
                       content=f"## Bloqueantes\nfalta el test {i}")
        for i in range(veces)
    ]


def test_cada_rechazo_incrementa_la_ronda(harness):
    harness.start(id="A-001")
    r1, r2 = _rechazar(harness, 2)
    assert r1.data["review_rounds"] == 1
    assert r2.data["review_rounds"] == 2
    assert r1.success and r2.success


def test_avisa_en_la_ronda_previa_al_limite(harness):
    harness.start(id="A-001")
    _, r2 = _rechazar(harness, 2)
    assert any("se bloquea" in w for w in r2.warnings)


def test_al_agotar_el_bucle_bloquea_y_escala(harness):
    harness.start(id="A-001")
    resultados = _rechazar(harness, 3)
    ultimo = resultados[-1]

    assert not ultimo.success
    assert ultimo.needs, "debe escalar al humano, no limitarse a fallar"
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "blocked"
    assert "3" in doc["features"][0]["blocked_reason"]


def test_el_informe_se_guarda_aunque_se_agote_el_bucle(harness):
    harness.start(id="A-001")
    _rechazar(harness, 3)
    informe = (harness.ctx.root / "harness" / "progress" / "reviewer-A-001.md").read_text()
    assert "falta el test 2" in informe, "el ultimo informe no debe perderse al bloquear"


def test_una_aprobacion_no_cuenta_como_ronda(harness):
    harness.start(id="A-001")
    r = harness.record(agent="reviewer", id="A-001", verdict="aprobado", content="ok")
    assert r.success
    assert r.data["review_rounds"] is None


def test_el_informe_de_otro_subagente_no_cuenta_como_ronda(harness):
    harness.start(id="A-001")
    r = harness.record(agent="implementer", id="A-001", verdict="fail", content="no pude")
    assert r.success
    assert r.data["review_rounds"] is None


def test_reabrir_la_feature_reinicia_el_contador(harness):
    harness.start(id="A-001")
    _rechazar(harness, 3)                      # queda blocked
    harness.start(id="A-001")                  # el humano la reabre

    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"
    assert doc["features"][0]["review_rounds"] == 0
    assert "blocked_reason" not in doc["features"][0]

    r = harness.record(agent="reviewer", id="A-001", verdict="rechazado", content="otra vez")
    assert r.success and r.data["review_rounds"] == 1


# -- contrato Gherkin (flujo SDD) ---------------------------------------------
def test_validate_gherkin_acepta_contrato_valido():
    texto = """Feature: Filtrado por fecha

  Scenario: S1 — fecha inclusiva
    Given una nota creada el 2024-01-01
    When se filtra por esa fecha
    Then aparece en el resultado
"""
    assert validate_gherkin(texto) == []


def test_validate_gherkin_rechaza_sin_feature():
    texto = """Scenario: S1 — algo
    Given un estado
    When pasa algo
    Then cambia
"""
    assert "Feature:" in " ".join(validate_gherkin(texto))


def test_validate_gherkin_rechaza_sin_scenario():
    texto = "Feature: algo\n\n  Given x\n"
    assert any("Scenario" in p for p in validate_gherkin(texto))


def test_validate_gherkin_rechaza_sin_pasos():
    texto = """Feature: algo

  Scenario: S1 — título
"""
    assert validate_gherkin(texto)  # sin Given/When/Then → no vacío


def test_write_feature_genera_borrador_y_deja_spec_ready(harness):
    result = harness.write_feature(id="A-001")
    assert result.success
    assert result.data["draft"] is True
    assert result.data["scenarios"] == 2  # A-001 tiene c1 y c2

    path = harness.ctx.root / "features" / "A-001.feature"
    assert path.exists()
    texto = path.read_text()
    assert "Feature:" in texto
    assert "Scenario:" in texto and "c1" in texto and "c2" in texto

    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "spec_ready"


def test_write_feature_con_content_propio_no_es_borrador(harness):
    gherkin = """Feature: Propia

  Scenario: S1 — límite
    Given x
    When y
    Then z
"""
    result = harness.write_feature(id="A-001", content=gherkin)
    assert result.success
    assert result.data["draft"] is False
    assert "Given x" in (harness.ctx.root / "features" / "A-001.feature").read_text()


def test_write_feature_con_gherkin_invalido_falla(harness):
    result = harness.write_feature(id="A-001", content="no es gherkin")
    assert not result.success
    assert "Gherkin" in result.message


def test_write_feature_sin_id_pide_id(harness):
    result = harness.write_feature()
    assert not result.success
    assert result.needs


def test_write_feature_de_feature_inexistente_falla(harness):
    assert not harness.write_feature(id="NO-EXISTE").success


def test_approve_abre_feature_solo_desde_spec_ready(harness):
    harness.write_feature(id="A-001")
    result = harness.approve(id="A-001")
    assert result.success

    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"
    current = (harness.ctx.root / "harness" / "progress" / "current-A-001.md").read_text()
    assert "features/A-001.feature" in current


def test_approve_sin_spec_ready_rechaza(harness):
    result = harness.approve(id="A-001")  # está pending, nunca tuvo spec
    assert not result.success
    assert "spec_ready" in result.message


def test_approve_sin_contrato_en_disco_rechaza(harness):
    harness.write_feature(id="A-001")
    (harness.ctx.root / "features" / "A-001.feature").unlink()
    result = harness.approve(id="A-001")
    assert not result.success
    assert "A-001.feature" in result.message


def test_approve_sin_id_pide_id(harness):
    result = harness.approve()
    assert not result.success
    assert result.needs


# -- F1: certeza (μ.cert) como puerta de cierre ---------------------------------
def test_finish_rechaza_certeza_baja_explicita(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(
        id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s", certainty=0.4
    )
    assert not result.success
    assert result.needs, "una feature con dudas no se cierra: escala, no falla en seco"
    assert "certeza" in result.message.lower()
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"  # NO se tocó


def test_finish_acepta_certeza_suficiente(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(
        id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s", certainty=0.9
    )
    assert result.success


def test_finish_hereda_la_certeza_baja_del_reviewer(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="## Criterios\ncumplidos", certainty=0.5)
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert not result.success, "si el reviewer dudó, el done hereda la duda"
    assert "certeza" in result.message.lower()


def test_finish_sin_reviewer_ni_certeza_cierra(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert result.success, "sin señal de duda, confianza plena — como siempre fue"


# -- GATE-3: el veredicto del reviewer es parte de la puerta ---------------------
# La rúbrica (agents/rubric.py) conecta la revisión con el gate: un 'done'
# sobre un rechazo del reviewer se salta la revisión entera. La certeza alta
# de quien cierra no lo anula — comparte el punto ciego de quien hizo la
# feature, que es justo lo que la revisión independiente corrige.

def test_finish_rechaza_sobre_un_rechazo_del_reviewer(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.record(agent="reviewer", id="A-001", verdict="rechazado",
                   content="## Bloqueantes\nfalta el test", certainty=0.9)
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert not result.success
    assert result.needs, "cerrar sobre un rechazo escala al bucle, no falla en seco"
    assert "rechazo" in result.message.lower() or "rechazado" in result.message.lower()
    doc = json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())
    assert doc["features"][0]["status"] == "in_progress"  # NO se tocó


def test_finish_rechaza_aunque_la_certeza_explicita_sea_alta(harness):
    """Una certeza alta de quien cierra no anula el NO del reviewer (GATE-3)."""
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.record(agent="reviewer", id="A-001", verdict="rechazado",
                   content="## Bloqueantes\nfalta el test")
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s",
                            certainty=0.99)
    assert not result.success, "el rechazo del reviewer es un NO explícito, no una duda suave"


def test_finish_acepta_veredicto_aprobado_del_reviewer(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="## Criterios\nR-1: cumplido", certainty=0.95)
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert result.success


def test_finish_registra_veredicto_y_certeza_en_el_historial(harness):
    """Traza del cierre en history.md: qué revisión avaló el done y con qué certeza."""
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="## Criterios\nR-1: cumplido", certainty=0.9)
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert result.success
    history = (harness.ctx.root / "harness" / "progress" / "history.md").read_text()
    assert "**Revisión:**" in history
    assert "aprobado" in history
    assert "0.90" in history


def test_finish_sin_informe_de_reviewer_lo_dice_en_el_historial(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    history = (harness.ctx.root / "harness" / "progress" / "history.md").read_text()
    assert "sin informe de reviewer" in history

def test_finish_devuelve_los_criterios_de_puerta_aplicados(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001")
    result = harness.finish(id="A-001", evidence="pytest: 3 passed, 0 failed en 0.4s")
    assert result.data["criterios_puerta"] == ["GATE-1", "GATE-2", "GATE-3", "GATE-4"]


def test_record_guarda_la_certeza_en_la_cabecera(harness):
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="## Criterios\ncumplidos", certainty=0.42)
    path = harness.ctx.root / "harness" / "progress" / "reviewer-A-001.md"
    assert "**Certeza:** 0.42" in path.read_text()


def test_record_clampa_la_certeza_a_01(harness):
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="ok", certainty=7.0)
    path = harness.ctx.root / "harness" / "progress" / "reviewer-A-001.md"
    assert "**Certeza:** 1.00" in path.read_text()


# -- F2: protocolo §1 (packet compacto de subagente) -----------------------------
PACKET_OK = json.dumps({
    "§": 1,
    "E": {"X": ["src/model.py", "feature"]},
    "S": {"X.tests": 14},
    "R": [],
    "Δ": ["X.nuevo→implementado@FEAT-007"],
    "μ": {"rol": "implementer", "cert": 0.95, "evidencia": "pytest: 14 passed"},
}, ensure_ascii=False)


def test_record_con_packet_escribe_frontmatter(harness):
    result = harness.record(agent="implementer", id="A-001",
                            content="## Qué hice\nsrc/model.py", packet=PACKET_OK)
    assert result.success
    path = harness.ctx.root / "harness" / "progress" / "implementer-A-001.md"
    text = path.read_text()
    assert "<!-- §1:" in text
    assert "implementado@FEAT-007" in text
    assert "Qué hice" in text, "la prosa convive con el packet"


def test_record_con_packet_hereda_la_certeza_del_packet(harness):
    harness.record(agent="implementer", id="A-001",
                   content="## Qué hice\nx", packet=PACKET_OK)
    path = harness.ctx.root / "harness" / "progress" / "implementer-A-001.md"
    assert "**Certeza:** 0.95" in path.read_text()


def test_record_rechaza_packet_no_json(harness):
    result = harness.record(agent="explorer", id="A-001", content="hola", packet="{roto")
    assert not result.success
    assert "packet" in result.message.lower()


def test_record_rechaza_packet_con_ejes_desconocidos(harness):
    result = harness.record(agent="explorer", id="A-001", content="hola",
                            packet='{"E":{},"μ":{"rol":"explorer"},"Zeta":1}')
    assert not result.success
    assert "desconocidos" in result.message


def test_record_rechaza_packet_sin_mu_rol(harness):
    result = harness.record(agent="explorer", id="A-001", content="hola",
                            packet='{"E":{},"S":{}}')
    assert not result.success
    assert "μ" in result.message


def test_record_rechaza_cert_fuera_de_rango(harness):
    result = harness.record(agent="explorer", id="A-001", content="hola",
                            packet='{"E":{},"μ":{"rol":"explorer","cert":1.7}}')
    assert not result.success
    assert "0 y 1" in result.message


def test_packet_sin_content_sigue_exigiendo_contenido(harness):
    result = harness.record(agent="explorer", id="A-001", packet=PACKET_OK)
    assert not result.success
    assert result.needs, "el packet resume, pero la prosa/evidencia sigue siendo obligatoria"


def test_antecedentes_devuelve_el_resumen_del_packet(harness):
    """`next` resume el precedente con su packet Δ/μ.cert, no con el extracto crudo."""
    from agents.agents.harness_agent import _leer_packet, _packet_resumen

    (harness.ctx.root / "harness" / "progress" / "implementer-B-001.md").write_text(
        "# implementer · B-001\n\n"
        "- **Fecha:** 2026-01-01\n- **Veredicto:** ok\n- **Certeza:** 0.95\n\n"
        f"<!-- §1: {PACKET_OK} -->\n\n## Qué hice\nx\n",
        encoding="utf-8",
    )
    packet = _leer_packet(harness.ctx.root / "harness" / "progress" / "implementer-B-001.md")
    assert packet is not None
    resumen = _packet_resumen(packet)
    assert "implementado@FEAT-007" in resumen
    assert "0.95" in resumen


# -- varios agentes a la vez: estado por feature -------------------------------
def _backlog(harness) -> dict:
    return json.loads((harness.ctx.root / "harness" / "featureslist.json").read_text())


def _write_backlog(harness, doc: dict) -> None:
    (harness.ctx.root / "harness" / "featureslist.json").write_text(json.dumps(doc))


def test_migra_un_current_previo_a_current_por_feature(harness):
    viejo = (
        "# Tarea actual\n\n**Feature:** A-001\n**Estado:** in_progress\n"
        "**Iniciada:** 2026-01-01\n**Responsable:** implementer\n\n"
        "## Objetivo\n\nla tarea en curso\n"
    )
    (harness.ctx.root / "harness" / "progress" / "current.md").write_text(viejo)

    assert harness.status().success

    migrado = (harness.ctx.root / "harness" / "progress" / "current-A-001.md").read_text()
    assert "la tarea en curso" in migrado
    indice = (harness.ctx.root / "harness" / "progress" / "current.md").read_text()
    assert "A-001" in indice
    assert "**Feature:** A-001" not in indice


def test_abrir_otra_no_pisa_el_estado_de_la_primera(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    harness.start(id="A-001", files="a.py")
    vivo_antes = (harness.ctx.root / "harness" / "progress" / "current-A-001.md").read_text()

    harness.start(id="C-001", files="b.py")

    vivo_despues = (harness.ctx.root / "harness" / "progress" / "current-A-001.md").read_text()
    assert vivo_antes == vivo_despues
    indice = (harness.ctx.root / "harness" / "progress" / "current.md").read_text()
    assert "A-001" in indice and "C-001" in indice


def test_cerrar_una_no_pisa_el_indice_de_la_otra(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.add(id="C-001", title="Tercera", criteria="c")
    harness.start(id="A-001", files="a.py")
    harness.start(id="C-001", files="b.py")
    harness.record(agent="reviewer", id="A-001", verdict="aprobado",
                   content="Certeza: 0.9\nVeredicto: aprobado")

    assert harness.finish(id="A-001", evidence="7 passed, 0 failed in 0.42s").success

    indice = (harness.ctx.root / "harness" / "progress" / "current.md").read_text()
    assert "C-001" in indice and "A-001" not in indice
    assert (harness.ctx.root / "harness" / "progress" / "current-C-001.md").exists()
    assert not (harness.ctx.root / "harness" / "progress" / "current-A-001.md").exists()


# -- next --worker y assign ---------------------------------------------------
def test_next_worker_retoma_lo_suyo(harness):
    harness.start(id="A-001", owner="w1")
    result = harness.next(worker="w1")
    assert result.success
    assert result.data["id"] == "A-001"
    assert "Retoma" in result.message


def test_next_worker_no_roba_lo_abierto_por_otro(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    harness.start(id="A-001", owner="w1", files="a.py")
    result = harness.next(worker="w2")
    assert result.success
    assert result.data["id"] == "C-001"


def test_next_worker_no_ofrece_lo_que_solapa(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    doc = _backlog(harness)
    doc["features"][0]["status"] = "in_progress"
    doc["features"][0]["touched_files"] = ["src/x.py"]
    doc["features"][2]["touched_files"] = ["src/x.py"]
    _write_backlog(harness, doc)
    result = harness.next(worker="w2")
    assert result.success
    assert "id" not in (result.data or {})
    assert result.data["in_progress"] == ["A-001"]


def test_next_sin_worker_sigue_retomando_lo_abierto(harness):
    harness.start(id="A-001", owner="w1")
    result = harness.next()
    assert result.success
    assert result.data["id"] == "A-001"


def test_assign_reparte_entre_workers(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    result = harness.assign(workers="w1;w2", count=2)
    assert result.success
    assert [a["worker"] for a in result.data["assigned"]] == ["w1", "w2"]
    abiertas = {f["id"]: f for f in _backlog(harness)["features"] if f["status"] == "in_progress"}
    assert set(abiertas) == {"A-001", "C-001"}
    assert abiertas["A-001"]["owner"] == "w1"
    assert abiertas["C-001"]["owner"] == "w2"
    for fid in abiertas:
        assert (harness.ctx.root / "harness" / "progress" / f"current-{fid}.md").exists()


def test_assign_no_reparte_con_solape(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    doc = _backlog(harness)
    doc["features"][0]["status"] = "in_progress"
    doc["features"][0]["touched_files"] = ["src/x.py"]
    doc["features"][2]["touched_files"] = ["src/x.py"]
    _write_backlog(harness, doc)
    result = harness.assign(workers="w1", count=1)
    assert result.success
    assert result.data["assigned"] == []
    assert result.data["skipped"][0]["id"] == "C-001"
    assert any("C-001" in w for w in result.warnings)


# -- cierre con dueño ---------------------------------------------------------
def test_finish_solo_lo_hace_el_owner(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001", owner="w1")

    denegado = harness.finish(
        id="A-001", evidence="7 passed, 0 failed in 0.42s", owner="w2",
    )
    assert not denegado.success
    assert denegado.needs
    assert _backlog(harness)["features"][0]["status"] == "in_progress"

    autorizado = harness.finish(
        id="A-001", evidence="7 passed, 0 failed in 0.42s", owner="w2", yes=True,
    )
    assert autorizado.success


def test_block_solo_lo_hace_el_owner(harness):
    harness.start(id="A-001", owner="w1")
    assert not harness.block(id="A-001", reason="x", owner="w2").success
    assert harness.block(id="A-001", reason="x", owner="w2", yes=True).success


def test_el_yes_de_la_cli_llega_a_la_accion(harness):
    _write_gate(harness.ctx.root, GATE_OK)
    harness.start(id="A-001", owner="w1")
    # `--yes` en la CLI se traduce en confirm=True (ver agents/cli.py).
    result = harness.run(
        "finish", id="A-001", evidence="7 passed, 0 failed in 0.42s",
        owner="w2", confirm=True,
    )
    assert result.success


# -- grafo de dependencias ----------------------------------------------------
def _graph_backlog(harness, features: list[dict]) -> None:
    _write_backlog(harness, {"version": 1, "project": "Test", "features": features})


def _node(fid: str, deps: list[str], status: str = "pending") -> dict:
    return {"id": fid, "title": fid, "description": "d",
            "acceptance_criteria": ["c"], "status": status, "depends_on": deps}


def test_validate_graph_detecta_autodependencia(harness):
    _graph_backlog(harness, [_node("A-001", ["A-001"])])
    result = harness.validate_graph()
    assert result.success
    ciclos = [p for p in result.data["problems"] if p["type"] == "ciclo"]
    assert ciclos, result.data["problems"]
    assert ciclos[0]["feature"] == "A-001 → A-001"


def test_validate_graph_detecta_ciclo_de_cuatro_nodos(harness):
    _graph_backlog(harness, [
        _node("A-001", ["B-001"]),
        _node("B-001", ["C-001"]),
        _node("C-001", ["D-001"]),
        _node("D-001", ["A-001"]),
    ])
    result = harness.validate_graph()
    assert result.success
    ciclos = [p for p in result.data["problems"] if p["type"] == "ciclo"]
    assert ciclos, result.data["problems"]
    assert ciclos[0]["feature"] == "A-001 → B-001 → C-001 → D-001 → A-001"


def test_validate_graph_no_marca_huerfana_si_alguien_depende(harness):
    """Una raíz de la que cuelga el resto no es una feature aislada."""
    _graph_backlog(harness, [
        _node("SCOPE-001", []),
        _node("DATA-001", ["SCOPE-001"]),
    ])
    result = harness.validate_graph()
    tipos = [p["type"] for p in result.data["problems"]]
    assert "huerfana" not in tipos


def test_validate_graph_marca_feature_aislada(harness):
    _graph_backlog(harness, [_node("X-001", [])])
    result = harness.validate_graph()
    assert any(p["type"] == "huerfana" and p["feature"] == "X-001"
               for p in result.data["problems"])


def test_validate_graph_marca_bloqueo_inecesario(harness):
    _graph_backlog(harness, [
        _node("A-001", [], status="done"),
        _node("B-001", ["A-001"], status="pending"),
    ])
    result = harness.validate_graph()
    assert any(p["type"] == "bloqueo_inecesario" and p["feature"] == "B-001"
               for p in result.data["problems"])


# -- concurrencia real sobre tmp_path -----------------------------------------
def test_add_concurrente_no_pierde_actualizaciones(harness):
    total = 8
    with ThreadPoolExecutor(max_workers=total) as pool:
        results = list(pool.map(
            lambda i: harness.add(id=f"X-{i:03d}", title=f"Extra {i}", criteria="c"),
            range(total),
        ))

    assert all(r.success for r in results), [r.message for r in results if not r.success]
    ids = {f["id"] for f in _backlog(harness)["features"]}
    assert {f"X-{i:03d}" for i in range(total)} <= ids


def test_start_concurrente_con_solape_solo_abre_una(harness):
    harness.add(id="C-001", title="Tercera", criteria="c")
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(harness.start, id="A-001", files="src/x.py")
        c = pool.submit(harness.start, id="C-001", files="src/x.py")
        resultados = [a.result(), c.result()]

    assert sum(1 for r in resultados if r.success) == 1, [r.message for r in resultados]
    abiertas = [f["id"] for f in _backlog(harness)["features"] if f["status"] == "in_progress"]
    assert len(abiertas) == 1


def test_lector_concurrente_nunca_ve_json_a_medias(harness):
    """os.replace es atómico: quien lee sin lock ve el JSON viejo o el nuevo, nunca uno parcial."""
    errores: list[str] = []
    parar = threading.Event()

    def lector() -> None:
        path = harness.ctx.root / "harness" / "featureslist.json"
        while not parar.is_set():
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                errores.append(str(exc))

    hilo = threading.Thread(target=lector)
    hilo.start()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(
                lambda i: harness.add(id=f"Y-{i:03d}", title=f"Otra {i}", criteria="c"),
                range(6),
            ))
    finally:
        parar.set()
        hilo.join()

    assert errores == []
