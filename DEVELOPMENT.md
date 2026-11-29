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

## Pruebas

```bat
python -m unittest tests.test_smoke -v
```

Con Rafael abierto:

```bat
.venv-whisper\\Scripts\\python.exe rafael_check.py --rapido
```

## CI

GitHub Actions (`.github/workflows/ci.yml`): `py_compile` + tests smoke en Windows.

## Higiene

- No subir logs, modelos, `.venv-whisper` ni `.env`.
- Puerto por defecto del servidor de voz: **8768**.
