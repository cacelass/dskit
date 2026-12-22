# harness — dueño del backlog y del progreso

Ejecuta la parte mecánica del arnés. No decide nada: los agentes markdown
(`lider`, `explorer`, `implementer`, `reviewer`) razonan, este escribe.

## Acciones

| Acción | Qué hace |
|--------|----------|
| `status` | Recuento del backlog + qué está in_progress + conflictos de ficheros + qué es elegible |
| `next [--worker <id>]` | La feature que toca (in_progress, o la primera con deps en done). Con `--worker`, no roba lo abierto por otro |
| `start --id <ID> [--files "r1;r2"]` | Abre la feature (owner, `current-<ID>.md`); con `--files` reclama lo que tocará |
| `claim --id <ID> --files "<ruta1>;<ruta2>"` | Reclama los ficheros que la feature tocará; rechaza si otro feature activo ya los reclama |
| `release --id <ID>` | Libera los ficheros reclamados por la feature (`touched_files` → `[]`) |
| `assign --workers "w1;w2" [--ids ...] [--count N]` | Reparte features elegibles entre workers (`in_progress`, owner, sin solape) |
| `write_feature --id <ID> [--content "<gherkin>"]` | Escribe `features/<ID>.feature` y deja la feature en `spec_ready` |
| `approve --id <ID>` | Puerta humana: aprueba la spec y abre la feature (`in_progress`) |
| `gate [--quick true]` | Ejecuta `./init.sh` y devuelve el veredicto estructurado |
| `finish --id <ID> --evidence "<salida real>" [--owner <w>] [--yes]` | Cierra la feature y escribe el histórico; solo su owner (o `--yes` humano) |
| `block --id <ID> --reason "<motivo>" [--owner <w>] [--yes]` | Marca bloqueada; solo su owner (o `--yes` humano) |
| `record --agent <a> --id <ID> --content "<informe>"` | Guarda `progress/<a>-<ID>.md` |
| `add --id <ID> --title "<t>" --criteria "a;b;c"` | Añade feature al backlog |
| `validate_graph` | Diagnóstico del grafo de dependencias: ciclos, referencias rotas, bloqueos innecesarios, huérfanas |

```bash
uv run python -m agents --json run harness next
uv run python -m agents --json run harness start --id DATA-001 --files "app/x.py;tests/test_x.py"
uv run python -m agents --json run harness assign --workers "w1;w2"
uv run python -m agents --json run harness write_feature --id DATA-001
uv run python -m agents --json run harness approve --id DATA-001
uv run python -m agents --json run harness gate
uv run python -m agents --json run harness validate_graph
uv run python -m agents --json run harness finish --id DATA-001 --evidence "$(make test 2>&1 | tail -5)"
```

Varios agentes pueden trabajar a la vez sobre features distintas mientras no
compartan ficheros. `harness/progress/current.md` es el índice de lo abierto y
cada feature tiene su `current-<ID>.md`; las escrituras del backlog van bajo
lock y son atómicas.

## Contrato Gherkin (flujo SDD)

El flujo spec-driven (extra `use_sdd`) añade una puerta humana antes de
codear: `write_feature` escribe el contrato Gherkin en `features/<ID>.feature`
(un escenario por criterio de aceptación, o el texto que le pases en
`--content`) y deja la feature en `spec_ready`. Solo `approve` —un paso
explícito del humano— la mueve a `in_progress`. La mutación de la feature se
mide después con el agente `mutation` (`skill mutation_agent`).

## Lo que rechaza

- **`finish` sin `./init.sh` en verde** → `success=false`. La regla del arnés es
  código, no un consejo.
- **`finish` sin `evidence`** → devuelve `needs`. Una afirmación no es evidencia.
- **`start` que solapa ficheros con otra feature abierta** → un recurso, un dueño.
- **`start` con `depends_on` sin cerrar** → primero las dependencias.
- **`claim` de ficheros que otro feature activo ya reclama** → un recurso, un dueño.
- **`claim` de una feature que no está `in_progress`** → ábrela primero.
- **`finish`/`block` de una feature que no es tuya** → devuelve `needs`; solo su owner, o un humano con `--yes`.
- **`add` con `depends_on` inexistente** → el backlog no se corrompe.
- **`approve` de algo que no está en `spec_ready`** → primero el contrato.
- **`write_feature` con Gherkin inválido** → el contrato no pasa la puerta roto.

## Por qué existe

Editar JSON a mano desde un prompt se rompe: comas, ids duplicados, estados
inventados, un `done` que nadie verificó. Este agente hace esas operaciones
de forma determinista y es el único dueño de `harness/featureslist.json`, `harness/progress/` y `features/`.

Ver el ciclo completo: `skill harness_workflow`.

<!-- BEGIN AUTOGEN — lo regenera `make prompts-sync`; no lo edites a mano -->

## Acciones

| Acción | Argumentos |
|--------|------------|
| `run harness status` | — |
| `run harness next` | `--worker` |
| `run harness start` | `--id`, `--owner`, `--files` |
| `run harness claim` | `--id`, `--files` |
| `run harness release` | `--id` |
| `run harness assign` | `--workers`, `--ids`, `--count` |
| `run harness write_feature` | `--id`, `--content` |
| `run harness approve` | `--id`, `--owner` |
| `run harness finish` | `--id`, `--evidence`, `--changes`, `--decisions`, `--pending`, `--certainty`, `--owner`, `--yes` |
| `run harness block` | `--id`, `--reason`, `--owner`, `--yes` |
| `run harness record` | `--agent`, `--id`, `--content`, `--verdict`, `--certainty`, `--packet` |
| `run harness gate` | `--quick` |
| `run harness add` | `--id`, `--title`, `--description`, `--criteria`, `--depends_on` |
| `run harness validate_graph` | — |

## Límites

**Rol.** Dueño mecánico del arnés: mantiene el backlog y el progreso, y ejecuta la puerta init.sh.

**No hace:**
- decidir QUÉ feature toca ni cómo implementarla → eso lo razonan los agentes markdown del arnés (lider, explorer, implementer, reviewer)
- escribir código del producto → 'refactor' y el implementer
- ejecutar los tests por su cuenta → los ejecuta init.sh, o el agente 'test'
- cerrar una feature sin evidencia → devuelve needs, nunca la da por buena
- cerrar una feature con el reviewer en rechazo → GATE-3, devuelve needs
- cerrar una feature con certeza baja salvo verificación explícita → devuelve needs
- dejar que dos features reclamen el mismo fichero → claim devuelve needs
- cerrar o bloquear una feature de otro worker sin autorización humana → devuelve needs

**Necesita que le den:** el id de la feature; la evidencia real de verificación para cerrarla

**Escribe en (nadie más toca esto):** harness/featureslist.json, harness/progress/, harness/memory.md, features/

**Se apoya en:** plan, test, review, memory

<!-- END AUTOGEN -->
