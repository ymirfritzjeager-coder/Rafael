# Desarrollo de Rafael

## Flujo Git

- Ramas: `feature/` o `fix/`.
- Commits pequeños y Pull Requests hacia `main`.
- `main` estable; revisa el PR antes de integrar.

## Variables de entorno

### Arranque (`RafaelVoz.cmd`)

| Variable | Default | Uso |
|----------|---------|-----|
| `RAFAEL_PORT` | `8768` | Servidor voz/chat |
| `RAFAEL_OLLAMA_API` | `http://127.0.0.1:11434/api` | API Ollama |
| `RAFAEL_NUM_CTX` | `4096` | Tokens de contexto |
| `RAFAEL_IMAGEGEN_ROOT` | carpeta del repo | Raíz ComfyUI |
| `RAFAEL_COMFY_CPU` | `0` | `1` = Comfy en CPU |

### Opcionales (código)

| Variable | Default | Uso |
|----------|---------|-----|
| `RAFAEL_MODEL` | `rafael-qwen3.5:4b` | Modelo Ollama |
| `RAFAEL_OCR_MAX_PAGES` | `30` | Límite OCR PDF |
| `RAFAEL_TESSERACT` | auto | Ruta tesseract |
| `RAFAEL_IMAGEGEN_PORT` | `8769` | Generador |
| `RAFAEL_IMAGEGEN_LOWVRAM` | auto | Fuerza lowvram |
| `RAFAEL_IMAGEGEN_VRAM_MB` | detectado | VRAM fija |
| `RAFAEL_IMAGEGEN_DEFAULT_MODEL` | auto | Checkpoint por defecto |
| `RAFAEL_URL` / `RAFAEL_IMAGEGEN_URL` | derivados | Solo `rafael_check.py` |

**Secretos:** no van en el repo ni en variables de Actions. Tokens OAuth en DPAPI (`%LOCALAPPDATA%\\Rafael\\`).

**CI:** no requiere secretos. Solo `env` públicos en el workflow.

## Pruebas locales

```bat
python -m unittest tests.test_smoke -v
```

Con Rafael abierto:

```bat
.venv-whisper\\Scripts\\python.exe rafael_check.py --rapido
```

## CI Windows (GitHub Actions)

Archivo: `.github/workflows/ci.yml`

| Modo | Cuándo | Runner |
|------|--------|--------|
| **GitHub** | push / PR (siempre) | `windows-latest` |
| **Self-hosted** | solo *Run workflow* manual | labels `self-hosted`, `Windows`, `rafael` |

Pasos comunes: `py_compile` de `rafael_*.py` + `unittest tests.test_smoke`.  
En self-hosted puedes marcar **run_local_check** para `rafael_check.py --rapido` (Rafael abierto en ese PC).

### Activar Actions (repo privado)

Settings → Actions → General → permitir workflows.

### Registrar un runner self-hosted (tu PC Windows)

1. GitHub → repo **Rafael** → **Settings** → **Actions** → **Runners** → **New self-hosted runner**.
2. Elige **Windows** x64. GitHub muestra comandos y un **token de un solo uso** (no lo guardes en el repo ni en commits).
3. En PowerShell (carpeta permanente, p. ej. `C:\\actions-runner`):

```powershell
mkdir C:\actions-runner; cd C:\actions-runner
# Descarga e invoca config según la UI de GitHub (URL del repo + token)
.
\config.cmd --url https://github.com/ymirfritzjeager-coder/Rafael --token <TOKEN_DE_LA_UI>
```

Cuando pida **labels**, añade: `rafael` (además de `self-hosted` y `Windows` que suele poner solo).

4. Instalar como servicio (recomendado):

```powershell
.\svc.cmd install
.\svc.cmd start
```

5. Comprueba en Settings → Runners que aparece **Idle** / online.

6. Actions → **CI** → **Run workflow** → runner = **self-hosted**.

**Requisitos en el PC del runner**

- Python 3.11+ en el PATH del **servicio** del runner (no solo de tu usuario interactivo).
- Red saliente a GitHub.
- No hace falta Ollama para el smoke; sí para `run_local_check`.

**Seguridad**

- Self-hosted solo en repos privados que controlas.
- El runner ejecuta lo que diga el workflow: no abras PRs de desconocidos con runners en tu máquina.
- Nunca subas el token del runner al repositorio.

### Ejecutar a mano (GitHub-hosted)

Actions → CI → Run workflow → runner = **github**.

Archivo: `.github/workflows/ci.yml`

| Dato | Valor |
|------|--------|
| Runner | `windows-latest` |
| Shell | PowerShell (`pwsh`) |
| Python | 3.11 |
| Triggers | push a `main` / `fix/**` / `feature/**`, PRs a `main`, y **Run workflow** manual |
| Pasos | `py_compile` de `rafael_*.py` + `unittest tests.test_smoke` |
| Secretos | ninguno |

### Activar Actions (repo privado)

1. GitHub → **Settings** → **Actions** → **General**
2. Actions permissions: **Allow all actions and reusable workflows** (o solo las de GitHub)
3. Workflow permissions: **Read repository contents** basta para este CI

### Ejecutar a mano

Actions → **CI** → **Run workflow** → rama `main` (o la que toque).

### Qué no hace el CI

No instala Ollama, Whisper ni ComfyUI. Es smoke de sintaxis y helpers. La prueba real del PC sigue siendo `rafael_check.py`.

## Higiene

- No subir logs, modelos, `.venv-whisper` ni `.env`.
- Puerto por defecto del servidor de voz: **8768**.
