# harness/progress/ — memoria externa del arnés

Esta carpeta existe para resolver un problema concreto: **el teléfono
descompuesto entre agentes.** Cuando el líder lanza un subagente, ese subagente
arranca con el contexto vacío. Si el resultado de su trabajo solo vive en su
ventana de contexto, se pierde en cuanto termina.

La regla es: **todo subagente escribe su resultado en un fichero de esta
carpeta antes de devolver el control.** El siguiente agente lee `harness/progress/` en
vez de releer el repositorio entero — menos tokens, menos degradación.

## Ficheros

**Nadie escribe aquí a mano.** El dueño de esta carpeta es el agente Python
`harness`; los agentes markdown le piden que escriba:

| Fichero | Se escribe con | Qué contiene |
|---------|----------------|--------------|
| `current.md` | `harness start` / `finish` / `block` / `approve` / `assign` | Índice de lo abierto (una fila por feature `in_progress`) |
| `current-<FEATURE-ID>.md` | `harness start` / `approve` / `assign` | Estado vivo de ESA feature: objetivo, criterios, bitácora y bloqueos |
| `history.md` | `harness finish` | Append-only: features cerradas con su evidencia |
| `<agente>-<FEATURE-ID>.md` | `harness record` | Resultado de una ejecución concreta |

`current.md` no guarda el estado de nadie: es un índice que se regenera desde
los `current-<ID>.md`. Abrir o cerrar una feature reescribe el índice y su
fichero, nunca el de las demás. Un `current.md` del layout viejo (uno solo,
global) se migra solo la primera vez que un agente lo lee: su contenido pasa a
`current-<ID>.md` sin perder la tarea en curso.

```bash
uv run python -m agents --json run harness record \
  --agent explorer --id FEAT-001 --verdict ok --content "<informe>"
```

## Varios agentes a la vez

El arnés admite varias features abiertas mientras no compartan ficheros. Todo
lo que escribe `harness/featureslist.json` pasa por un lock de fichero
(`harness/.backlog.lock`, `flock`) y una escritura atómica
(`tempfile` + `os.replace`): dos agentes a la vez se serializan en vez de
perder la última actualización.

```bash
# abrir declarando lo que vas a tocar (separados por ';')
uv run python -m agents run harness start --id FEAT-001 --owner w1 --files "app/x.py;tests/test_x.py"

# ¿qué hago yo? — no roba lo abierto por otro worker
uv run python -m agents run harness next --worker w1

# repartir varias elegibles entre workers (una por worker por defecto)
uv run python -m agents run harness assign --workers "w1;w2" --count 2

# cerrar/bloquear: solo el owner, o un humano con --yes
uv run python -m agents run harness finish --id FEAT-001 --evidence "..." --yes
```

Reglas:

- `start` rechaza **solo el solape real** de `touched_files` con otra feature
  `in_progress`; varias sin solape es trabajo en paralelo legítimo.
- `finish` y `block` exigen ser el `owner` de la feature; `--yes` es la
  autorización humana explícita para saltarse esa comprobación.
- `status` e `init.sh` solo avisan de varias `in_progress` cuando comparten
  ficheros.

## Formato de los ficheros de subagente

Nombre: `explorer-DATA-001.md`, `implementer-FEAT-001.md`, `reviewer-FEAT-001.md`.
La cabecera (fecha y veredicto) la pone `harness record`; tú aportas el cuerpo:

```markdown
## Qué hice
## Qué encontré / qué cambié
## Evidencia
(comandos ejecutados y su salida — no "los tests pasan", sino la salida real)
## Qué falta
```

## Reglas

1. **Evidencia, no afirmaciones.** «Los tests pasan» no vale; pega la salida de
   `./init.sh` o de `pytest`. El arnés existe para que los agentes demuestren su
   trabajo, no para que lo declaren.
2. **Un fichero por ejecución.** No sobrescribas el resultado de otro subagente.
3. **Corto.** Si un fichero de progreso pasa de ~100 líneas, resume: el objetivo
   es ahorrar contexto, no fabricar más.
4. **`current.md` se regenera al abrir o cerrar**, y el resumen de la feature
   cerrada se añade a `history.md`. Los ficheros de subagente se pueden borrar
   cuando la feature está en `history.md`.

## Aislamiento entre subagentes

Un veredicto no hereda la narrativa de quien implementó: el `reviewer` no lee
el informe del `implementer`, revisa los criterios de la feature, el diff de
las rutas tocadas y ejecuta la puerta. Su veredicto se registra en
`reviewer-<FEATURE-ID>.md` con `harness record`. El líder pasa rutas y
criterios a cada subagente, nunca el contenido del informe de otro: cada
worker arranca en sesión limpia.

## Las otras dos memorias

`harness/progress/` no es la única memoria del proyecto, y no se pisan:

| Dónde | Dueño | Plazo |
|-------|-------|-------|
| `harness/progress/` | `harness` | La feature en curso y el histórico de features |
| `agents/workspace/memory/` | `memory` | Trayectorias de ejecución de agentes |
| `docs/vault/` | `knowledge` | Conocimiento estable del proyecto y sus datos |

Un hallazgo duradero (por qué se eligió un modelo, qué significa una columna)
no vive aquí: pídele a `knowledge` que lo escriba en `docs/vault/`. Esto es
memoria de trabajo, no de archivo.

## Buscable, no solo legible

Esta carpeta y `harness/featureslist.json` entran en el índice semántico del proyecto,
así que el histórico se consulta en lenguaje natural en vez de releyéndolo:

```bash
make index-rag
uv run python -m agents --json run rag search --query "¿por qué elegimos K=4?"
uv run python -m agents --json run doc search --query "qué se decidió sobre las features"
```

Ejecuta `make index-rag` después de cerrar una feature — si no, el histórico
nuevo no está en el índice.

Si algún día esto se queda corto, lo único que cambia es dónde escribe el
agente `harness` (SQLite, DuckDB, un backend remoto compartido). El protocolo
de `AGENTS.md` no cambia: solo cambia el soporte.
