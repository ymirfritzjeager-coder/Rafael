# Generador de imágenes local de Rafael

Rafael abre este generador desde el botón **Crear imágenes**. El motor usa ComfyUI en modo local y la interfaz te deja elegir entre varios modelos. Cualquier archivo `.safetensors` o `.ckpt` que copies en `ComfyUI/models/checkpoints` aparece solo en el selector al recargar la página.

## Modelos

| Modelo | Archivo | Tamaños | VRAM | Licencia |
|---|---|---|---|---|
| DreamShaper 8 (Stable Diffusion 1.5) | el que ya tienes | 512 px | 4 GB (modo `--lowvram`) | Mira su página en Hugging Face |
| Stable Diffusion XL base 1.0 | `sd_xl_base_1.0.safetensors` | 1024 px | unos 8 GB (estimación) | CreativeML Open RAIL++-M |
| FLUX.1 schnell (fp8) | `flux1-schnell-fp8.safetensors` | 1024 px | 16 GB recomendados | Apache 2.0: uso personal y comercial |
| FLUX.1 dev (fp8) | `flux1-dev-fp8.safetensors` | 1024 px | 16 GB recomendados | No comercial: revisa su licencia antes de usarlo en trabajos de pago |

Si vas a vender imágenes o usarlas en un negocio, FLUX.1 schnell es la opción más clara por su licencia. Revisa siempre la licencia de cada modelo que añadas.

### Dónde descargarlos

Copia el archivo en `ComfyUI/models/checkpoints`.

- FLUX.1 schnell: <https://huggingface.co/Comfy-Org/flux1-schnell> (archivo `flux1-schnell-fp8.safetensors`)
- FLUX.1 dev: <https://huggingface.co/Comfy-Org/flux1-dev> (archivo `flux1-dev-fp8.safetensors`)
- SDXL base: <https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0> (archivo `sd_xl_base_1.0.safetensors`)

Los modelos FLUX y SDXL no caben en una GTX 970. La interfaz te avisa cuando el modelo elegido supera la memoria de la tarjeta, pero no te lo impide.

## Cómo elige el modelo y la configuración

- **Detección de la tarjeta.** Al arrancar, Rafael lee la VRAM con `nvidia-smi`. Si es menor de 6 GB lanza ComfyUI con `--lowvram`; si no, lo lanza sin ese modo. Si no puede leer la VRAM, mantiene `--lowvram` por seguridad.
- **Modelo por defecto.** El de mayor calidad que cabe en la tarjeta, en este orden: FLUX.1 schnell, SDXL, Stable Diffusion 1.5 y FLUX.1 dev.
- **Opciones por modelo.** Los tamaños y los pasos cambian según la familia del modelo.
- **Familia.** Un nombre de archivo con «flux» se trata como FLUX, con «xl» como SDXL, y el resto como Stable Diffusion 1.5.

### Variables de entorno (opcionales)

- `RAFAEL_IMAGEGEN_LOWVRAM=1` o `0`: fuerza el modo `--lowvram` o lo desactiva.
- `RAFAEL_IMAGEGEN_VRAM_MB=16000`: fija la VRAM si la detección falla.
- `RAFAEL_IMAGEGEN_DEFAULT_MODEL=archivo.safetensors`: fija el modelo por defecto.

### Modelos con otro nombre (`rafael_models.json`)

Si un modelo no se detecta bien por su nombre, crea `rafael_models.json` junto a `rafael_imagegen.py`:

```json
{
  "mi_modelo.safetensors": { "family": "sdxl", "label": "Mi modelo SDXL" }
}
```

Familias válidas: `sd15`, `sdxl`, `flux_schnell` y `flux_dev`. El campo `label` es opcional.

## Estilos disponibles

Fotografía realista, anime, ilustración digital, fantasía, acuarela, óleo, pixel art y render 3D. Cada modelo responde distinto a cada estilo, y los modelos pequeños suelen tener más dificultad con texto legible, manos y cambios precisos de identidad.

## Editar una foto

Si eliges una foto, el generador la usa como punto de partida y aparece el control **Cuánto puede cambiar la foto**:

- Un valor bajo (20-40 %) conserva casi todo y cambia sobre todo el estilo.
- Un valor medio (50-65 %) respeta la composición y cambia los detalles según tu descripción.
- Un valor alto (80 % o más) la usa solo como inspiración.

Es una edición por estilo y detalles, no una edición exacta: no sirve para quitar un objeto concreto o cambiar solo una parte. Eso necesita modelos de edición más grandes, pensados para una tarjeta de 16 GB o más.

La foto se reescala al tamaño elegido antes de usarla, para que una foto grande no agote la memoria de la tarjeta. Se guarda de forma temporal en la carpeta `input` de ComfyUI y el servicio la borra al terminar.

## Privacidad

La interfaz y el motor escuchan únicamente en `127.0.0.1`. Además, el servicio rechaza las peticiones que no vienen de su propia página (por ejemplo, de otra web abierta en tu navegador). Las imágenes generadas quedan en `ComfyUI/output`.

## Licencias

- ComfyUI: GPL-3.0, paquete oficial portable de Comfy-Org.
- Modelos: cada uno tiene su propia licencia, indicada arriba y en su página de Hugging Face.

## Z-Image-Turbo instalado

Estos archivos están instalados en ComfyUI y aparecen en sus selectores oficiales:

- `ComfyUI/models/diffusion_models/z_image_turbo_bf16.safetensors`
- `ComfyUI/models/text_encoders/qwen_3_4b.safetensors`
- `ComfyUI/models/vae/ae.safetensors`

El VAE se descargó del repositorio oficial [Tongyi-MAI/Z-Image-Turbo](https://huggingface.co/Tongyi-MAI/Z-Image-Turbo/tree/main/vae). ComfyUI documenta este conjunto y esas carpetas en su [flujo de Z-Image-Turbo](https://docs.comfy.org/tutorials/image/z-image/z-image-turbo).

**Rafael no lo ofrece todavía en su selector de imágenes:** el generador integrado usa modelos de checkpoint, mientras que Z-Image necesita un flujo separado con modelo de difusión, codificador y VAE. Además, la GTX 970 de este equipo tiene 4 GB de VRAM; ComfyUI indica 16 GB para Z-Image-Turbo. Rafael conserva Stable Diffusion 1.5 como modelo activo. Los archivos quedan listos para usar en un equipo compatible mediante su flujo de ComfyUI.

En este PC, ComfyUI utiliza la GTX 970 en modo `--lowvram` para Stable Diffusion 1.5. Ollama se mantiene aislado en CPU por su error PTX; ese ajuste no desactiva la GPU del generador.