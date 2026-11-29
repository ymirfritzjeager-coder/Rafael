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

**Secretos (Notion, Gmail, IBKR, Perplexity):** no van en variables ni en el repo. Se guardan cifrados (DPAPI) en `%LOCALAPPDATA%\\Rafael\\`.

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
