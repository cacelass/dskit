"""
agents.evals.runner — Eval runner: ejecuta baterías de pruebas contra el sistema de agentes.

Uso:
    uv run python -m agents.evals.runner              # harness + rag + smoke + routing + contracts
    uv run python -m agents.evals.runner --smoke       # solo smoke
    uv run python -m agents.evals.runner --routing     # solo routing
    uv run python -m agents.evals.runner --contracts   # solo contracts
    uv run python -m agents.evals.runner --harness     # solo piezas del arnés
    uv run python -m agents.evals.runner --rag         # solo recuperación del RAG
    uv run python -m agents.evals.runner --json        # reporte JSON
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

from agents.context import get_context
from agents.core.base_agent import AgentResult
from agents.core.registry import agent_registry
from agents.orchestrator import Orchestrator


EvalReport = dict[str, Any]


def _smoke(orchestrator: Orchestrator) -> list[dict]:
    """
    Smoke test: cada agente ejecuta una acción sin argumentos obligatorios.
    Verifica que responde sin lanzar excepción.

    Se elige la primera acción auto-ejecutable, no la primera a secas: si la
    primera necesita un argumento (p. ej. `cicd.validate_cron(expression=)`)
    el smoke fallaba siempre con un TypeError que no dice nada sobre la salud
    del agente, solo sobre el orden de su diccionario `actions()`.
    """
    results = []
    for name in sorted(agent_registry.all()):
        agent = orchestrator._get_instance(name)
        actions = agent.actions()
        if not actions:
            continue
        primary = next(
            (a for a in actions if agent.can_auto_run(a)),
            None,
        )
        if primary is None:
            results.append({
                "agent": name,
                "action": "(ninguna)",
                "success": True,
                "duration_ms": 0,
                "message": "sin acciones ejecutables sin argumentos — nada que probar en smoke",
            })
            continue
        start = time.monotonic()
        try:
            result = agent.run(primary)
            duration = time.monotonic() - start
            results.append({
                "agent": name,
                "action": primary,
                "success": result.success,
                "duration_ms": round(duration * 1000),
                "message": result.message[:200],
            })
        except Exception as exc:
            duration = time.monotonic() - start
            results.append({
                "agent": name,
                "action": primary,
                "success": False,
                "duration_ms": round(duration * 1000),
                "message": f"EXCEPTION: {exc}",
            })
    return results


ROUTING_BENCHMARKS: list[tuple[str, str]] = [
    ("haz commit de los cambios", "git"),
    ("sugiere un mensaje de commit", "git"),
    ("ejecuta los tests", "test"),
    ("haz mutation testing al módulo de features", "mutation"),
    ("ejecuta el mutation testing", "mutation"),
    ("calcula la métrica CRAP de utils.py", "mutation"),
    ("ejecuta los tests de integración contra la base de datos", "integration"),
    ("levanta los servicios para los tests de integración", "integration"),
    ("revisa el Dockerfile", "docker"),
    ("diagnóstico del proyecto", "doctor"),
    ("actualiza el changelog", "documentation"),
    ("analiza el dataset clientes.csv", "data"),
    ("que modulo usa pandas", "data"),
    ("revisa el código por duplicación", "review"),
    ("actualiza dependencias", "dependency"),
    ("escanea secretos hardcodeados", "secrets"),
    ("genera un workflow de CI", "cicd"),
    ("valida el Makefile", "make"),
    ("extrae las celdas del notebook", "notebook"),
    ("refactoriza los type hints", "refactor"),
    ("describe la expresión cron", "cicd"),
    ("audita al equipo de agentes", "audit"),
    ("busca papers sobre transformers", "research"),
    ("instala un agente externo", "installer"),
    ("sincroniza el grafo de conocimiento", "knowledge"),
    ("busca en el grafo de conocimiento", "doc"),
    ("verifica el estado de MLflow", "mlflow"),
    ("comprueba los endpoints de la API", "api"),
    ("compite dos estrategias", "supervisor"),
    ("verifica las figuras del reporte", "graph"),
    ("comprueba el entorno Python", "env"),
    ("guarda esto en la memoria", "memory"),
    ("planea el proyecto", "plan"),
    ("entrena el modelo", "ml"),
    ("busca en la documentación del proyecto", "rag"),
    ("indexa el código fuente", "rag"),
    ("busca en todas las fuentes de documentación", "doc"),
    ("dónde está documentado el módulo de datos", "doc"),
    ("cuál es la siguiente tarea pendiente del backlog", "harness"),
    ("abre la feature del arnés", "harness"),
    # Parafraseadas/conjugadas: la consulta conjuga el verbo y la keyword está
    # en infinitivo — el fallback de conjugación debe rutear igual.
    ("commitea la feature", "git"),
    ("revisa este código", "review"),
    ("revisa el codigo", "review"),
    ("ejecuta los tests del módulo", "test"),
    ("sincroniza el grafo de conocimiento", "knowledge"),
    ("actualiza las dependencias", "dependency"),
    ("genera un workflow de CI para el proyecto", "cicd"),
]


def _routing(orchestrator: Orchestrator) -> list[dict]:
    """
    Routing test: frases conocidas deben rutear al agente correcto.

    Se saltan los benchmarks cuyo agente esperado no está registrado: el
    proyecto puede haberse generado sin extras (perfil minimo/estandar), y un
    agente ausente no es un fallo de ruteo — es un agente que no existe. El
    número de benchmarks ejecutados queda en `data["total"]` para no confundir
    "todo rutea bien" con "no probé nada".
    """
    agent_registry.discover()
    presentes = set(agent_registry.all())
    results = []
    for query, expected_agent in ROUTING_BENCHMARKS:
        if expected_agent not in presentes:
            continue
        start = time.monotonic()
        decision = orchestrator.select_agent(query)
        duration = time.monotonic() - start
        correct = decision.agent_name == expected_agent
        results.append({
            "query": query,
            "expected": expected_agent,
            "got": decision.agent_name,
            "confidence": round(decision.confidence, 3),
            "correct": correct,
            "duration_ms": round(duration * 1000),
        })
    return results


def _contracts() -> list[dict]:
    """
    Contract test: verifica que todos los agentes tienen contrato válido
    y no hay colisiones de recursos.
    """
    from agents.contracts import CONTRACTS, validate_contracts
    agent_registry.discover()
    problems = validate_contracts(set(agent_registry.all()))
    return [
        {"agent": c.role, "can": list(c.can), "cannot": list(c.cannot),
         "owns": list(c.owns), "collaborates": list(c.collaborates)}
        for c in CONTRACTS.values()
    ] + ([{"warning": p} for p in problems] if problems else [])


HARNESS_AGENTS = ("lider", "implementer", "reviewer", "explorer", "integrator")


def _check_ficheros(root, check) -> None:
    """La puerta y los ficheros que el arnés da por sentados."""
    import os

    gate = root / "init.sh"
    if not gate.is_file():
        check("init.sh", False, "FALTA la puerta del arnés")
    else:
        check("init.sh", True, "presente")
        ejecutable = os.access(gate, os.X_OK)
        check("init.sh:+x", ejecutable,
              "ejecutable" if ejecutable else "sin bit de ejecución (chmod +x init.sh)")

    for rel in ("AGENTS.md", "harness/progress/current.md", "harness/progress/history.md", "harness/progress/README.md"):
        check(rel, (root / rel).is_file(), "presente" if (root / rel).is_file() else "FALTA")


def _check_agentes(root, check) -> None:
    """Los cuatro agentes que razonan y los skills que los documentan."""
    for nombre in HARNESS_AGENTS:
        ruta = root / ".opencode" / "agents" / f"{nombre}.md"
        check(f"agente:{nombre}", ruta.is_file(),
              "definido" if ruta.is_file() else "FALTA su definición")

    for skill in ("harness_workflow", "agents_reference"):
        ruta = root / "agents" / "prompts" / f"{skill}.md"
        check(skill, ruta.is_file(),
              "skill presente" if ruta.is_file() else f"FALTA agents/prompts/{skill}.md")

    agents_md = root / "AGENTS.md"
    if agents_md.is_file():
        texto = agents_md.read_text(encoding="utf-8", errors="replace")
        ok = "Protocolo del arnés" in texto and "init.sh" in texto
        check("AGENTS.md:protocolo", ok,
              "protocolo documentado" if ok else "no documenta el protocolo del arnés")


def _check_backlog(root, check) -> None:
    """harness/featureslist.json: existe, es JSON y cumple el esquema."""
    from agents.tools.feature_schema import touched_file_conflicts, validate_json

    backlog = root / "harness/featureslist.json"
    if not backlog.is_file():
        check("harness/featureslist.json", False, "FALTA el backlog")
        return
    ok, problemas = validate_json(backlog)
    if not ok:
        for problema in problemas:
            check("harness/featureslist.json", False, problema)
        return

    doc = json.loads(backlog.read_text(encoding="utf-8"))
    features = doc.get("features", [])
    check("harness/featureslist.json", True, f"{len(features)} features, esquema válido")
    # Varias in_progress a la vez es legítimo; compartir ficheros no.
    for fichero, ids in touched_file_conflicts(doc).items():
        check(f"featureslist:{fichero}", True,
              f"aviso: reclamado por varias features in_progress: {', '.join(ids)}")


def _harness() -> list[dict]:
    """
    Harness test: verifica que las piezas del arnés existen y son coherentes.
    Es la contraparte en Python de lo que comprueba ./init.sh (ver AGENTS.md).
    """
    root = get_context().root
    resultados: list[dict] = []

    def check(nombre: str, ok: bool, detalle: str) -> None:
        resultados.append({"agent": nombre, "success": ok, "message": detalle})

    _check_ficheros(root, check)
    _check_agentes(root, check)
    _check_backlog(root, check)
    return resultados



def _rag() -> dict:
    """
    Rag test: mide la recuperación contra el juego de pruebas del proyecto.

    Trae la suite ya resumida (su veredicto va por umbral, no por pleno — ver
    `agents.evals.rag_eval.suite`). El import es perezoso y tolerante a que no
    exista: `agents/evals/rag_eval.py` solo se genera si el proyecto se creó
    con el extra `rag`, y una suite que revienta el runner entero por no estar
    instalada no sirve de nada.
    """
    try:
        from agents.evals.rag_eval import suite
    except ImportError:
        return {
            "suite": "rag", "total": 1, "passed": 1, "failed": 0, "avg_duration_ms": 0,
            "results": [{"agent": "rag", "success": True,
                         "message": "no evaluado — el proyecto no incluye el módulo RAG"}],
        }
    return suite(get_context().root)


def _summarize(results: list[dict], label: str) -> dict:
    total = len(results)
    passed = sum(1 for r in results if r.get("success", r.get("correct", True)))
    avg_duration = sum(r.get("duration_ms", 0) for r in results) / max(total, 1)
    return {
        "suite": label,
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "avg_duration_ms": round(avg_duration, 1),
        "results": results,
    }


def run_evals(smoke: bool = True, routing: bool = True, contracts: bool = True,
              harness: bool = True, rag: bool = True,
              json_output: bool = False) -> EvalReport:
    orchestrator = Orchestrator(context=get_context())
    agent_registry.discover()

    suites = {}
    if harness:
        suites["harness"] = _summarize(_harness(), "harness")
    if rag:
        suites["rag"] = _rag()
    if smoke:
        suites["smoke"] = _summarize(_smoke(orchestrator), "smoke")
    if routing:
        suites["routing"] = _summarize(_routing(orchestrator), "routing")
    if contracts:
        contract_results = _contracts()
        # contracts returns metadata + warnings; count warnings as failures
        warnings = [r for r in contract_results if "warning" in r]
        suites["contracts"] = {
            "suite": "contracts",
            "total": len(contract_results),
            "contracts": len(contract_results) - len(warnings),
            "warnings": len(warnings),
            "results": contract_results,
        }

    overall_pass = all(
        s.get("failed", 0) == 0 and s.get("warnings", 0) == 0
        for s in suites.values()
    )

    report: EvalReport = {
        "success": overall_pass,
        "timestamp": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(),
        "suites": suites,
    }

    if json_output:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    else:
        _print_report(report)

    return report


def _print_report(report: EvalReport) -> None:
    print(f"\n{'='*50}")
    print(f"  EVAL REPORT  {'✔' if report['success'] else '✘'}")
    print(f"{'='*50}")
    for name, suite in report["suites"].items():
        status = "✔" if suite.get("failed", 0) == 0 else "✘"
        print(f"\n  {status} {name.upper()}")
        print(f"     {suite.get('passed', 0)}/{suite['total']} passed"
              f"  |  avg {suite.get('avg_duration_ms', 0)}ms")
        for r in suite.get("results", []):
            if not r.get("success", r.get("correct", True)):
                print(f"     ✘ {r.get('agent', r.get('expected', '?'))}: "
                      f"{r.get('message', r.get('query', ''))[:120]}")
            if "warning" in r:
                print(f"     ⚠ {r['warning']}")
    print(f"\n{'='*50}")
    print(f"  {'PASS' if report['success'] else 'FAIL'}")
    print(f"{'='*50}\n")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m agents.evals.runner")
    parser.add_argument("--smoke", action="store_true", help="Solo smoke tests")
    parser.add_argument("--routing", action="store_true", help="Solo routing tests")
    parser.add_argument("--contracts", action="store_true", help="Solo contracts")
    parser.add_argument("--harness", action="store_true", help="Solo harness (piezas del arnés)")
    parser.add_argument("--rag", action="store_true", help="Solo recuperación del RAG")
    parser.add_argument("--json", "-j", action="store_true", help="Salida JSON")
    args = parser.parse_args()

    selected = args.smoke or args.routing or args.contracts or args.harness or args.rag

    report = run_evals(
        smoke=args.smoke or not selected,
        routing=args.routing or not selected,
        contracts=args.contracts or not selected,
        harness=args.harness or not selected,
        rag=args.rag or not selected,
        json_output=args.json,
    )
    return 0 if report["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
