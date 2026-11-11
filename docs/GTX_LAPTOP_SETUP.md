# Local AI video on the GTX 1650 laptop: test setup

Goal: find out whether the second laptop (i5-9300H, GTX 1650 4 GB) can turn a still photo into a short
moving clip (image-to-video) fast enough to use overnight. Cost: $0. Nothing here touches the main PC.

**Be ready for a "no".** 4 GB of video memory is below what most guides ask for (6-8 GB). This setup uses the
smallest model that does image-to-video, compressed, with part of it kept in system RAM. Expect roughly
10-30 minutes per 3-4 second clip, at about 640×384.

## What you need

- Windows 10/11, a recent **NVIDIA driver** (GeForce Experience or nvidia.com)
- **16 GB system RAM** recommended (8 GB may work, very slowly)
- ~15 GB free disk space
- [7-Zip](https://www.7-zip.org/) to unpack the ComfyUI download

## 1. Install ComfyUI (portable, NVIDIA)

1. Go to **github.com/comfyanonymous/ComfyUI** → Releases, and download the **Windows portable for NVIDIA**
   package (`ComfyUI_windows_portable_nvidia.7z`).
2. Unpack it to a short path, e.g. `C:\ComfyUI_windows_portable\`.
3. Copy `run_lowvram.bat` (next to this guide, in `docs\`) into that folder.

## 2. Add the GGUF loader (lets ComfyUI load compressed models)

Open a terminal in `C:\ComfyUI_windows_portable\` and run:

```bat
git clone https://github.com/city96/ComfyUI-GGUF ComfyUI\custom_nodes\ComfyUI-GGUF
python_embeded\python.exe -m pip install -r ComfyUI\custom_nodes\ComfyUI-GGUF\requirements.txt
```

(No git? Download the repository as a ZIP from github.com/city96/ComfyUI-GGUF and unpack it into
`ComfyUI\custom_nodes\ComfyUI-GGUF`.)

## 3. Download the model (LTX-Video 0.9.6 distilled, GGUF)

From **huggingface.co/city96/LTX-Video-0.9.6-distilled-gguf**:

| File | Put it in |
|---|---|
| The **Q4_K_M** `.gguf` model (start here; try Q5/Q6 later only if memory allows) | `ComfyUI\models\diffusion_models\` |
| The VAE file listed on that model card | `ComfyUI\models\vae\` |

Text encoder (T5): from **huggingface.co/city96/t5-v1_1-xxl-encoder-gguf**, the **Q4_K_M** file →
`ComfyUI\models\text_encoders\`. It runs mostly from system RAM.

"Distilled" means it needs only ~8 sampling steps, which is what makes a slow card usable at all.

## 4. Start ComfyUI

Double-click `run_lowvram.bat`. A browser tab opens at `http://127.0.0.1:8188`.

## 5. Build the test (one clip)

1. **Workflow → Browse Templates → Video**, open the **LTXV image to video** template.
2. Replace the model loader with **Unet Loader (GGUF)** (search "GGUF" after double-clicking empty canvas),
   pick the Q4_K_M model, and connect it where the old loader was. Do the same with **CLIPLoader (GGUF)** for the
   T5 file, type **ltxv**.
3. Settings:

| Setting | Value | Why |
|---|---|---|
| Width × height | **640 × 384** | Fits 4 GB; the pipeline upscales to 1080p |
| Frames (length) | **73** (≈3 s at 24 fps) | LTX needs 8n+1 frames; start short |
| Steps | **8** | Distilled model |
| CFG | **1.0** | Distilled models want ~1 |
| Batch size | **1** | |
| VAE decode | **VAE Decode (Tiled)**, tile 256 | Avoids running out of memory at the end |

4. Load a test photo, e.g. a pump or valve photo from `D:\Youtube\media\_stock\` on the main PC (copy one across).
5. Prompt (describe motion, not a new scene):
   `slow camera push-in, water gently flowing through the pipe, steady realistic lighting, no text`
6. Click **Queue** and **time it**.

## 6. Tell me the result

Send me: the time for one clip, whether it finished without an out-of-memory error, and the clip itself
(ComfyUI saves it under `ComfyUI\output\`).

- **Under ~15 minutes and it looks acceptable:** I build the overnight hand-off. The main PC writes a shot list
  plus photos into a shared folder, this laptop renders them overnight, and the main PC's checklist review
  vets every clip like stock footage.
- **Slower, black frames or out-of-memory:** see Troubleshooting; if it still fails, we stay with the free 3D-motion
  stills on the main PC.

## Troubleshooting

| Problem | Try |
|---|---|
| Out of memory | 512 × 320, 49 frames; make sure the tiled VAE decode is used; close other apps (Chrome) |
| Black or blank output | GTX 16-series cards sometimes misbehave in half precision: edit `run_lowvram.bat` and add `--force-fp32` (slower) |
| Very slow, GPU idle | Check `nvidia-smi` shows the GPU in use; make sure the laptop is plugged in and on the "Best performance" power mode |
| Node missing (red box) | The ComfyUI-GGUF install in step 2 didn't finish; restart ComfyUI after installing |

The model sizes, folder names and template name above follow the model cards and community guides as of
this writing; if a name differs slightly in your download, use the closest match.
