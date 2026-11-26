# Rafael en local: guía de la integración

Todo se ejecuta en tu PC. Rafael abre dos servicios en `127.0.0.1`:

| Función | Servicio | Programa |
|---|---|---|
| LLM (chat) | Rafael, puerto 8768 | Ollama (en tu configuración, en CPU) |
| Transcripción de audio y de vídeos de YouTube | Rafael, puerto 8768 | Whisper, FFmpeg y yt-dlp |
| Transcripción de documentos | Rafael, puerto 8768 | pypdf y Tesseract OCR |
| Texto a imagen y edición de imagen | Generador, puerto 8769 | ComfyUI |

## Archivos

- `rafael_voice.py` y `voice_ui.html`: servidor y página principal de Rafael. Novedades: documentos, lectura de textos largos por partes y página de estado.
- `rafael_imagegen.py` y `image_agent.html`: generador de imágenes con selector de modelo y control de cuánto cambia una foto.
- `rafael_check.py`: comprueba en tu PC que cada función funciona.
- `GeneradorLocal-README.md`: modelos de imagen, descargas y licencias.
- `Rafael.exe`: lanzador con doble clic (código fuente en `launcher-src`).
- `RafaelVoz.cmd`: el lanzador de siempre con los nombres cambiados. Arranca Ollama, el servidor y el generador.

## Instalación

1. Copia todos los archivos en la carpeta donde tienes `.venv-whisper` y `tools`. Sustituyen a los anteriores: no mezcles versiones con nombres distintos, y arranca siempre con `RafaelVoz.cmd`.
2. Para transcribir audio, instala el motor que usa Rafael en su entorno:
   - .venv-whisper\Scripts\python.exe -m pip install -r speech-requirements.txt

Para leer documentos instala los paquetes en el entorno de Rafael:
   - PDF con texto: `.venv-whisper\Scripts\pip install pypdf`
   - PDF escaneados: `.venv-whisper\Scripts\pip install pypdfium2 pillow`
3. Para leer imágenes y PDF escaneados (OCR) instala Tesseract. Descarga el instalador de Windows de UB Mannheim en <https://github.com/UB-Mannheim/tesseract/wiki>. Instala por defecto solo el inglés, así que descarga `spa.traineddata` de <https://github.com/tesseract-ocr/tessdata> y cópialo en la carpeta `tessdata` de Tesseract, normalmente `C:\Program Files\Tesseract-OCR\tessdata`.
4. Cierra Rafael y ábrelo con `RafaelVoz.cmd`.

Word (.docx), texto, CSV, JSON, HTML y subtítulos se leen sin instalar nada.

## Arrancar Rafael con doble clic (`Rafael.exe`)

Copia `Rafael.exe` en la misma carpeta que `RafaelVoz.cmd` y haz doble clic. Para tenerlo en el escritorio, clic derecho sobre el archivo, «Mostrar más opciones», «Enviar a» y «Escritorio (crear acceso directo)».

- Si Rafael ya está abierto, solo abre la página en el navegador.
- Si no, ejecuta `RafaelVoz.cmd` sin ventana negra y se cierra cuando termina. El propio `RafaelVoz.cmd` abre el navegador.
- Si algo falla, o tarda más de 90 segundos, abre `RafaelVoz.cmd` con ventana para que veas el error.
- No instala nada y no toca el registro: solo busca `RafaelVoz.cmd` en su carpeta.

El ejecutable no está firmado, así que Windows puede mostrar «Windows protegió su PC». Pulsa «Más información» y «Ejecutar de todas formas», y si tu antivirus lo bloquea, usa `RafaelVoz.cmd` directamente, que hace lo mismo. Puedes comprobar que es el que compilé con su huella SHA-256 (`Get-FileHash Rafael.exe`):

`8328f209b27da0e6f3f07b03fcbe697bff4f0cc01be9acd5f224672c1dc8f48b`

Para compilarlo tú mismo con MinGW-w64, usa los archivos de `launcher-src`:

```
x86_64-w64-mingw32-windres Rafael.rc -O coff -o Rafael.res
x86_64-w64-mingw32-gcc -municode -mwindows -O2 -s -static -o Rafael.exe Rafael.c Rafael.res -lws2_32 -lshell32
```

## Comprobar que funciona

Con Rafael abierto, ejecuta en la carpeta de Rafael:

```
.venv-whisper\Scripts\python.exe rafael_check.py
```

Cada prueba termina en **OK**, **AVISO** (falta algo opcional, con la instrucción para arreglarlo) o **FALLO**. Opciones:

- `--rapido`: no pide respuestas reales al LLM ni a Whisper.
- `--generar`: genera de verdad una imagen y una edición, y las guarda como `rafael_check_imagen.png` y `rafael_check_edicion.png`. En una tarjeta pequeña tarda unos minutos.
- `--youtube ENLACE`: prueba también un vídeo de YouTube.

La página `http://127.0.0.1:8768/api/health` muestra el estado del núcleo; la sección «Sistema» de Rafael reúne también paneles y conexiones.


## Paneles, ajustes y estado del sistema

Rafael abre ahora directamente en el panel **Vida**. Usa el selector superior «Sección» para volver a Conversación o abrir Mercados, Noticias, Configuración y Sistema.


- **Vida:** fecha y hora local, tiempo de Maó, tareas/agenda/calendario consultados desde Notion y correo importante sin leer de Gmail (remitente, asunto, fecha y vista del mensaje).
- **Mercados:** cotizaciones públicas de Kraken en EUR y gráficos de TradingView; el panel de Interactive Brokers se habilita tras autorizar la conexión.
- **Noticias:** titulares de Menorca · Es Diari y El Economista; la búsqueda de Perplexity queda disponible al guardar su API key.
- **Configuración:** abre la sección del mismo nombre en Rafael para configurar servidores, guardar claves Bearer/API cifradas con DPAPI y comenzar OAuth de Notion, Gmail e Interactive Brokers. Gmail requiere un cliente OAuth de Google Cloud; Rafael muestra la URL de retorno que hay que registrar (la guía oficial está en https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server). Notion e IBKR intentan descubrir el flujo OAuth MCP del proveedor y registran dinámicamente el cliente si el servidor lo permite. Si el proveedor no ofrece esa opción, Rafael explica el dato que falta.
- **Sistema:** muestra salud de Ollama, voz, documentos/OCR, generador y conexiones. Desde esa vista se puede iniciar y abrir el generador de imágenes sin cerrar Rafael.
- **Datos sensibles:** las contraseñas de Notion, Gmail e IBKR no se escriben en Rafael. Se introducen únicamente en las páginas de autorización oficiales; Rafael guarda los tokens cifrados localmente.

El autocomprobador también revisa la presencia de estas secciones, la ubicación de Menorca, las cotizaciones públicas, los titulares y el estado de las conexiones MCP. Las conexiones no autorizadas se muestran como aviso, no como fallo del núcleo.

## Cómo usar cada función

- **Documentos:** pulsa «＋ Documento» y elige un PDF, un Word, una imagen o un texto. Rafael muestra cuántos caracteres leyó y con qué método, ofrece descargar la transcripción en `.txt` y, si la casilla «Resumir» está activa, Ollama prepara un resumen.
- **Textos largos:** un modelo pequeño no puede leer un documento entero de una vez. Si el texto es largo, Rafael lo lee por partes, toma notas de cada una y responde con ellas. Esto se aplica a documentos, vídeos de YouTube y audios largos.
- **Editar una foto:** en el generador, elige una foto y ajusta «Cuánto puede cambiar la foto».

## Ajustes opcionales (variables de entorno en `RafaelVoz.cmd`)

- `RAFAEL_MODEL`: modelo de Ollama que se elige por defecto (`rafael-qwen3.5:4b` si no lo cambias). Si ese modelo no existe, Rafael elige el primero que encuentre.
- `RAFAEL_NUM_CTX`: tokens de contexto que se envían a Ollama, por ejemplo `8192`. Si no lo pones, Rafael no lo envía y se usa el valor de Ollama. Con más contexto cabe más texto por parte, pero el modelo va más lento y usa más memoria.
- `RAFAEL_OCR_MAX_PAGES`: páginas de un PDF escaneado que se leen con OCR (30 por defecto).
- `RAFAEL_TESSERACT`: ruta de `tesseract.exe` si no está en la carpeta habitual.

## Cambios de esta versión

- Documentos: PDF, Word, imágenes y texto, con OCR para escaneos.
- Textos largos por partes para documentos, YouTube y audios largos.
- Generador con varios modelos (Stable Diffusion 1.5, SDXL y FLUX) y control de cuánto cambia la foto.
- Arreglo: la interfaz anterior del generador no enviaba el modelo y el servidor lo rechazaba.
- Seguridad: ambos servicios rechazan peticiones que no vienen de su propia página, para que otra web abierta en el navegador no pueda usarlos.
- `rafael_check.py` revisa el núcleo, los nuevos paneles y las conexiones; la sección «Sistema» muestra su estado dentro de Rafael.
- Todo el sistema pasa a llamarse Rafael: archivos, variables, interfaz, instrucciones del asistente, icono y lanzador.

## Límites

- La edición de imágenes es por estilo y detalles, no es una edición exacta. Quitar un objeto o cambiar solo una parte requiere modelos más grandes, pensados para el PC nuevo.
- El OCR no es perfecto: en las pruebas leyó bien texto, números y la ñ, pero perdió la diéresis de «pingüino».
- Ollama en CPU y Whisper en CPU son lentos con textos y audios largos.
- La GTX 970 solo mueve modelos de Stable Diffusion 1.5. SDXL y FLUX necesitan una tarjeta de unos 8 GB y de 16 GB, respectivamente.

## Compatibilidad del generador

En la GTX 970 el acceso directo inicia ComfyUI en modo CPU para evitar el PTX de CUDA incompatible con esta arquitectura. La generación funciona con menor velocidad. El ajuste se encuentra en RafaelVoz.cmd (RAFAEL_COMFY_CPU=1).
