"""
agents.core.base_agent — Contrato que debe cumplir todo agente del sistema.

Un agente:
1. Declara quién es (`name`, `description`) y qué sabe hacer (`capabilities`,
   una lista de palabras clave usada por el `Orchestrator` para el ruteo).
2. Expone sus acciones como métodos públicos normales, usables directamente
   sin pasar por el orquestador (`GitAgent().suggest_commit_message()`).
3. Implementa `run(action, **kwargs)` como despacho uniforme a esos métodos,
   para que el `Orchestrator` y la CLI puedan invocar cualquier agente sin
   conocer su API interna de antemano.

Todo método público de un agente debe devolver un `AgentResult`, nunca lanzar
una excepción hacia arriba directamente: los errores esperables (herramienta
no instalada, archivo no encontrado...) se capturan y se devuelven como
`AgentResult(success=False, ...)`. Esto mantiene al `Orchestrator` y a la CLI
simples: no necesitan un `try/except` por cada agente.
"""

from __future__ import annotations

import inspect
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from agents.context import SharedContext, get_context
from agents.exceptions import ActionNotSupportedError


# Conjugaciones frecuentes -> forma canónica que declaran las capabilities.
# El ruteo compara palabra completa (no subcadena), así que "revisa" no
# acierta la capability "revisar" ni "commitea" acierta "commit": la consulta
# llega conjugada y la palabra clave está en infinitivo. En vez de un stemmer
# general (que reintroduciría el bug de subcadenas que prohíbe
# test_can_handle_no_substring_match), se expande la consulta con la forma
# canónica cuando el match exacto no encuentra nada.
_CONJUGACIONES: dict[str, str] = {
    "commitea": "commit", "commitean": "commit", "commitear": "commit",
    "revisa": "revisar", "revisas": "revisar", "revisan": "revisar",
    "revisando": "revisar", "reviso": "revisar",
    "actualiza": "actualizar", "actualizas": "actualizar", "actualizan": "actualizar",
    "ejecuta": "ejecutar", "ejecutas": "ejecutar", "ejecutan": "ejecutar",
    "genera": "generar", "generas": "generar", "generan": "generar",
    "indexa": "indexar", "indexas": "indexar", "indexan": "indexar",
    "navega": "navegar", "navegas": "navegar", "navegan": "navegar",
    "sincroniza": "sincronizar", "sincronizas": "sincronizar", "sincronizan": "sincronizar",
    "refactoriza": "refactorizar", "refactorizas": "refactorizar",
    "corre": "correr", "corren": "correr",
    "cierra": "cerrar", "cierras": "cerrar", "cierran": "cerrar",
    "compara": "comparar", "compite": "competir",
    "planea": "planificar", "planifica": "planificar",
}


def _expandir_conjugacion(text: str) -> str:
    return " ".join(_CONJUGACIONES.get(w, w) for w in text.split())


def _fold(text: str) -> str:
    """
    Minúsculas sin acentos. El ruteo compara palabra completa, así que sin
    esto la tilde parte la coincidencia: un usuario escribe "documentación" y
    la palabra clave declarada es "documentacion" — misma palabra, cero
    puntos. En un proyecto en español eso descarta media consulta típica.
    """
    # La eñe se protege antes de descomponer: NFD la parte en "n" + tilde
    # combinante, así que el filtro de acentos la convertiría en "n". Pero la
    # ñ no es una "n con adorno", es otra letra — "año" y "ano" no son la
    # misma palabra, y un agente no debería creer que sí.
    protected = text.lower().replace("ñ", "\0")
    folded = "".join(
        ch for ch in unicodedata.normalize("NFD", protected)
        if unicodedata.category(ch) != "Mn"
    )
    return folded.replace("\0", "ñ")


@dataclass
class AgentResult:
    """Resultado uniforme que devuelve cualquier acción de cualquier agente."""

    success: bool
    agent: str
    action: str
    message: str
    data: Any = None
    warnings: list[str] = field(default_factory=list)
    # Preguntas pendientes: si a la acción le falta información que solo el
    # humano puede dar, se devuelve success=False con la lista de preguntas
    # aquí — NUNCA se inventa un valor. Es el mecanismo estándar de "pedir
    # información" del sistema (lo usa PlanAgent, y cualquier agente puede
    # usarlo igual).
    needs: list[str] = field(default_factory=list)
    # Qué de seguro está el agente de su propio resultado, 0..1 (idea `μ.cert`
    # del codec trasgo). El default es 1.0: un agente determinista que ejecutó
    # la herramienta y la vio responder no tiene motivo para dudar. Quien lo
    # baje es el que sabe — el ruteo heurístico con confianza baja, el
    # reviewer que no le convence el diff. `harness.finish` la usa como puerta:
    # un `done` con certeza baja es una ronda que iba a fallar.
    certainty: float = 1.0

    def __bool__(self) -> bool:
        return self.success

    def __repr__(self) -> str:
        status = "OK" if self.success else "FAIL"
        return f"<AgentResult {status} {self.agent}.{self.action}: {self.message}>"


class BaseAgent(ABC):
    """
    Clase base de todos los agentes.

    Subclases obligatorias a definir:
        name          : str  — identificador único, usado en el registro y la CLI
        description   : str  — una línea, qué hace este agente
        capabilities  : list[str] — palabras clave para el ruteo del Orchestrator

    Subclases deben implementar:
        actions()  -> dict[str, Callable[..., AgentResult]]
            Mapa {nombre_de_accion: metodo_bound}. Es la fuente de verdad que
            usan `run()`, la CLI y `describe()` — defínelo una sola vez.
    """

    name: str = "base"
    description: str = "Agente base (no debe instanciarse directamente)."
    capabilities: list[str] = []

    def __init__(self, context: SharedContext | None = None):
        self.ctx = context or get_context()

    @abstractmethod
    def actions(self) -> dict[str, Any]:
        """Devuelve {nombre_accion: metodo} para despacho uniforme vía run()."""
        raise NotImplementedError

    def run(self, action: str, /, **kwargs) -> AgentResult:
        """
        Despacho genérico: `agent.run("suggest_commit_message")`.

        Toda ejecución que pasa por aquí (CLI, Orchestrator, GStack,
        delegate_to) queda registrada en el log de auditoría
        (`agents/workspace/audit/audit.jsonl`, ver `agents/audit.py`) — es
        la base para medir y mejorar a los agentes con el agente `audit`.

        Y es también la puerta: las acciones que el contrato del agente marca
        como destructivas no se ejecutan por aquí sin `confirm=True` (ver
        `agents/permissions.py`). Este es el camino de los automatismos; el
        que se salta la puerta —llamar al método directo— es el de una
        persona escribiendo Python a propósito.
        """
        import time

        from agents import audit, permissions, redaction

        available = self.actions()
        if action not in available:
            raise ActionNotSupportedError(
                f"El agente '{self.name}' no soporta la acción '{action}'. "
                f"Acciones disponibles: {sorted(available)}"
            )

        confirmado = bool(kwargs.pop("confirm", False))
        if confirmado and "yes" in inspect.signature(available[action]).parameters:
            # `--yes` de la CLI llega aquí como confirm. Las acciones que
            # distinguen "lo pide el dueño" de "lo autoriza un humano" (finish y
            # block del arnés) reciben además yes=True; el resto no cambia.
            kwargs.setdefault("yes", True)
        confirm_string = kwargs.pop("confirm_string", None)

        needs_confirm = not confirmado and permissions.requiere_confirmacion(self.name, action, kwargs)
        if needs_confirm:
            if permissions.exige_nombre(self.name, action, kwargs, self.ctx):
                mensaje, needs = permissions.peticion_nombre(self.name, action, kwargs)
            else:
                mensaje, needs = permissions.peticion(self.name, action, kwargs)
            # Se audita: lo que un agente INTENTÓ hacer y no se le dejó es
            # justo el dato que hace falta para saber si la puerta estorba o
            # está salvando el repositorio.
            audit.record(
                self.ctx, agent=self.name, action=action, success=False,
                duration_ms=0.0, message="bloqueado: falta confirmación",
                kwarg_names=sorted(kwargs),
            )
            return AgentResult(False, self.name, action, mensaje, needs=needs)

        # La escalera crítica: aunque venga `confirm=True`, si la acción exige
        # el nombre del objetivo y no coincide, se corta igual. Un reflejo no
        # teclea el nombre exacto de la cosa que va a destruir.
        if (
            permissions.exige_nombre(self.name, action, kwargs, self.ctx)
            and not permissions.nombre_valido(self.name, action, confirm_string, kwargs)
        ):
            mensaje, needs = permissions.peticion_nombre(self.name, action, kwargs)
            audit.record(
                self.ctx, agent=self.name, action=action, success=False,
                duration_ms=0.0, message="bloqueado: falta --confirm-string",
                kwarg_names=sorted(kwargs),
            )
            return AgentResult(False, self.name, action, mensaje, needs=needs)

        start = time.perf_counter()
        try:
            result = available[action](**kwargs)
        except Exception as exc:
            # Los agentes no deberían dejar escapar excepciones (ver docstring
            # del módulo), pero si ocurre, se audita igualmente antes de
            # propagarla — un fallo no auditado es invisible para `audit`.
            audit.record(
                self.ctx, agent=self.name, action=action, success=False,
                duration_ms=(time.perf_counter() - start) * 1000,
                message="excepción no controlada", error=f"{type(exc).__name__}: {exc}",
                kwarg_names=sorted(kwargs),
            )
            raise

        # Se redacta ANTES de auditar y de devolver: el `message` va a la
        # ventana del modelo y a un fichero en disco, y ninguno de los dos es
        # sitio para una credencial (ver agents/redaction.py).
        redaction.redactar_resultado(result)

        # Una destructiva ejecutada por confirmación humana real (no por
        # DSKIT_ASSUME_YES) se marca en el log: es la señal de la racha de
        # aprobaciones que mide la fatiga (ver agents/permissions.py).
        aprobada_por_humano = (
            not permissions.puerta_desactivada()
            and confirmado
            and action in permissions.acciones_destructivas(self.name)
        )

        audit.record(
            self.ctx, agent=self.name, action=action, success=result.success,
            duration_ms=(time.perf_counter() - start) * 1000,
            message=result.message, warnings=len(result.warnings),
            kwarg_names=sorted(kwargs),
            certainty=getattr(result, "certainty", None),
            confirmed=aprobada_por_humano,
        )
        return result

    def can_handle(self, query: str) -> float:
        """
        Puntúa 0..1 cuánto de relevante es este agente para `query`, en base a
        coincidencias de `capabilities` en el texto (case-insensitive, por
        PALABRA/FRASE COMPLETA con límites `\\b` — no subcadena).

        Importante: usar subcadena en vez de límites de palabra es un bug
        real que encontré probando esto — "ci" (palabra clave de un agente
        de CI/CD) es subcadena literal de "dependencias" (depen-CI-as), lo
        que enrutaba consultas sobre dependencias al agente equivocado por
        pura coincidencia de caracteres, no de palabras.

        También encontré (al arreglar lo anterior) que normalizar por
        `len(capabilities)` penaliza a los agentes con una lista de
        capacidades más completa: dos agentes con 1 acierto cada uno, pero
        uno con 5 keywords declaradas y otro con 12, no deberían competir en
        desventaja el segundo solo por haber documentado más sinónimos. Por
        eso cada acierto suma un valor fijo (0.4), sin dividir por el total
        de capacidades del agente.

        Y el recall se resuelve con un fallback explícito, no con stemming:
        "commitea la feature" no acierta 'commit' ni "revisa el codigo"
        acierta 'revisar' porque la consulta conjuga el verbo y la palabra
        clave está en infinitivo. Un stemmer general reintroduciría el bug
        de subcadenas (por eso la suite lo prohíbe), así que el fallback
        expande la consulta con una tabla acotada de conjugaciones frecuentes
        y reintenta, solo cuando el match exacto no ha acertado nada.

        Es una heurística simple y determinista a propósito (ver filosofía en
        `agents/README.md`: estos agentes no son un chatbot). Si en el futuro
        quieres un ruteo más inteligente, este es el único método a sobreescribir
        o a sustituir por una llamada a un LLM — el resto del sistema no cambia.
        """
        if not self.capabilities:
            return 0.0
        text = _fold(query)
        matched = [kw for kw in self.capabilities if re.search(rf"\b{re.escape(_fold(kw))}\b", text)]
        if not matched:
            # Recall: la consulta llega conjugada ("revisa", "commitea") y la
            # palabra clave está en infinitivo. El match exacto no ve la
            # conjugación (límites \b), así que se expande la consulta con la
            # forma canónica y se reintenta — solo aquí, solo si nada acertó,
            # para no alterar el ranking cuando ya hay aciertos exactos.
            expandida = _expandir_conjugacion(text)
            if expandida != text:
                matched = [kw for kw in self.capabilities if re.search(rf"\b{re.escape(_fold(kw))}\b", expandida)]
        if not matched:
            return 0.0
        # Cada acierto vale por las PALABRAS que cubre, no por ser un acierto.
        # Contar aciertos a secas hacía que dos palabras genéricas ganaran a
        # una frase específica: en "busca en el grafo de conocimiento",
        # `knowledge` sumaba 2 (grafo + conocimiento) y `docsearch` solo 1
        # (busca en el grafo) — ganaba el genérico justo cuando la frase
        # larga es la señal más fiable de intención.
        covered = sum(len(kw.split()) for kw in matched)
        # Desempate por especificidad entre coberturas iguales. Caso real:
        # "pre-commit" acierta 'pre-commit' (env) y también 'commit' (git, el
        # guion es límite de palabra). El bonus (≤0.1) nunca puede alterar el
        # ranking entre coberturas distintas (0.4 cada palabra cubierta).
        specificity = min(0.1, sum(len(kw) for kw in matched) * 0.001)
        return min(1.0, covered * 0.4 + specificity)

    def action_aliases(self) -> dict[str, list[str]]:
        """
        Hook opcional: {nombre_de_accion: [palabras clave adicionales]}.
        `best_action` ya adivina razonablemente bien cuando el nombre de la
        acción comparte palabras con la consulta (ideal para consultas en
        inglés o con términos técnicos como "commit", "docker", "changelog").
        Falla más cuando la consulta está en español y el nombre de la acción
        no comparte ninguna palabra reconocible (p. ej. "suggest_commit_message"
        no tiene ninguna palabra en común con "sugiere un mensaje").

        No es obligatorio definir esto para cada acción — solo tiene sentido
        donde hay ambigüedad real entre dos acciones parecidas (ver
        `GitAgent.action_aliases` para el caso concreto que motivó esto:
        diferenciar "haz un commit" de "sugiéreme un mensaje de commit").
        """
        return {}

    def best_action(self, query: str) -> str | None:
        """
        Adivina qué acción de `self.actions()` encaja mejor con `query`, por
        solapamiento de palabras entre el texto y el propio nombre de la
        acción (p. ej. "generate_changelog" -> {"generate", "changelog"}),
        más las palabras extra de `action_aliases()` si el agente las define.

        Deliberadamente no requiere que cada agente declare keywords por
        acción — usa el nombre de la acción tal cual, así funciona igual de
        bien para acciones de agentes futuros sin tocar este método. Es una
        heurística de convención, no de comprensión real: nombra bien tus
        acciones (verbo_sustantivo, en snake_case) y esto funciona; nómbralas
        de forma opaca y esto no adivinará nada útil.
        """
        text_words = set(re.findall(r"[a-záéíóúñ]+", query.lower()))
        if not text_words:
            return None
        aliases = self.action_aliases()
        best_name, best_score = None, 0
        for action_name in self.actions():
            action_words = set(action_name.split("_"))
            for alias in aliases.get(action_name, []):
                action_words |= set(re.findall(r"[a-záéíóúñ]+", alias.lower()))
            score = len(text_words & action_words)
            if score > best_score:
                best_name, best_score = action_name, score
        return best_name

    def can_auto_run(self, action_name: str) -> bool:
        """
        True si `action_name` se puede ejecutar sin argumentos adicionales
        (todos sus parámetros, aparte de `self`, tienen valor por defecto).
        El `Orchestrator` solo ejecuta una acción adivinada automáticamente
        cuando esto es cierto — si la acción necesita un argumento
        obligatorio (p. ej. `message` en `commit_with_changelog`), no hay
        forma honesta de adivinarlo desde una frase en lenguaje natural sin
        un LLM de por medio, así que no se intenta.
        """
        method = self.actions().get(action_name)
        if method is None:
            return False
        signature = inspect.signature(method)
        for param in signature.parameters.values():
            if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                continue
            if param.default is inspect.Parameter.empty:
                return False
        return True

    def describe(self) -> dict[str, Any]:
        from agents.contracts import contract_for

        info = {
            "name": self.name,
            "description": self.description,
            "capabilities": self.capabilities,
            "actions": sorted(self.actions()),
        }
        contract = contract_for(self.name)
        if contract is not None:
            info["contract"] = contract.as_dict()
        return info
